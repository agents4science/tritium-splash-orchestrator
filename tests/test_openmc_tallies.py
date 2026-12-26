"""OpenMC tallies are per source particle: leakage and heat must not depend on run size."""

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from src.backends.globus_neutronics import GlobusNeutronicsBackend
from src.backends.openmc_backend import OpenMCBackend
from src.compute.functions import run_openmc_neutronics

SOURCE_EV = 14.1e6
HEATING_LOCAL_MT = 901


class FakeMaterial:
    def __init__(self, name=None):
        self.nuclides = []

    def add_nuclide(self, name, percent, percent_type="ao"):
        self.nuclides.append(SimpleNamespace(name=name, percent=percent))

    def add_element(self, element, percent, percent_type="ao"):
        self.add_nuclide({"Be": "Be9", "F": "F19"}[element], percent)

    def set_density(self, units, density):
        pass

    def get_nuclides(self):
        return [nuclide.name for nuclide in self.nuclides]


@pytest.fixture
def physics(monkeypatch):
    """Fake OpenMC returning these per-source-particle means for the tallies a run declares."""
    truth = SimpleNamespace(
        leakage=0.2,
        heat=0.8 * SOURCE_EV,  # eV per source neutron, gamma energy included
        reactions={name: {301, HEATING_LOCAL_MT} for name in ("Li6", "Li7", "Be9", "F19")},
        runs=0,
    )
    declared = {}
    salt = FakeMaterial()
    settings = MagicMock(temperature={})

    def tally(name):
        declared[name] = SimpleNamespace(name=name, filters=[], scores=[])
        return declared[name]

    def get_tally(name):
        mean = {
            "current": truth.leakage,
            "(n,Xt)": 1.1,
            "heating-local": truth.heat,
            # Plain "heating" leaves out gamma energy when photons are not transported.
            "heating": 0.87 * truth.heat,
        }[declared[name].scores[0]]
        return SimpleNamespace(mean=np.array([mean]), std_dev=np.array([0.01 * mean]))

    def simulate(**_):
        truth.runs += 1
        truth.temperature = (salt.temperature, settings.temperature.get("method"))
        return "statepoint.h5"

    statepoint = MagicMock()
    statepoint.get_tally.side_effect = get_tally
    statepoint.__enter__.return_value = statepoint

    openmc = MagicMock()
    openmc.Settings.return_value = settings
    openmc.Material.return_value = salt
    openmc.Tally = tally
    openmc.StatePoint.return_value = statepoint
    openmc.Model.side_effect = lambda geometry, materials, settings, tallies: SimpleNamespace(
        settings=settings, run=simulate
    )
    openmc.run.side_effect = simulate
    openmc.data.DataLibrary.from_xml.return_value.get_by_material.side_effect = lambda name: (
        {"path": name} if name in truth.reactions else None
    )
    openmc.data.IncidentNeutron.from_hdf5.side_effect = lambda path: truth.reactions[path]
    monkeypatch.setitem(sys.modules, "openmc", openmc)
    monkeypatch.setitem(sys.modules, "openmc.data", openmc.data)
    monkeypatch.setenv("OPENMC_CROSS_SECTIONS", "/fake/cross_sections.xml")
    return truth


def _local(particles=10_000, li6=0.3, source_energy_mev=14.1, kelvin=900.0):
    backend = OpenMCBackend()
    geometry = backend.create_geometry("spherical", 100, 50, "FLiBe")
    result = backend.run_transport(geometry, source_energy_mev, particles, li6, kelvin, None)
    return result.heat_transport_efficiency, result.neutron_leakage


def _remote(particles=10_000, li6=0.3, kelvin=900.0):
    result = run_openmc_neutronics(li6, 50.0, kelvin, particles=particles)
    if result["status"] == "error":
        raise RuntimeError(result["error"])
    return result["heat_transport_efficiency"], result["neutron_leakage"]


both_paths = pytest.mark.parametrize("run", [_local, _remote])


@both_paths
@pytest.mark.parametrize("particles", [1_000, 100_000])
def test_leakage_does_not_depend_on_run_size(physics, run, particles):
    assert run(particles)[1] == pytest.approx(0.2)


@both_paths
def test_leakage_is_not_clamped(physics, run):
    # Neutron multiplication in beryllium can leak more than one neutron per source neutron.
    physics.leakage = 1.37
    assert run()[1] == pytest.approx(1.37)


@both_paths
@pytest.mark.parametrize("particles", [1_000, 100_000])
def test_heat_does_not_depend_on_run_size(physics, run, particles):
    assert run(particles)[0] == pytest.approx(0.8)


@both_paths
@pytest.mark.parametrize("share", [0.05, 0.6, 1.12])
def test_heat_is_the_deposited_share_of_source_energy(physics, run, share):
    # Li-6 capture releases energy, so the share can pass 1.
    physics.heat = share * SOURCE_EV
    assert run()[0] == pytest.approx(share)


def test_local_heat_uses_the_requested_source_energy(physics):
    physics.heat = 1.225e6
    assert _local(source_energy_mev=2.45)[0] == pytest.approx(0.5)


@pytest.mark.parametrize("energy", [0.0, -14.1, float("nan"), float("inf")])
def test_local_run_rejects_an_unusable_source_energy(physics, energy):
    with pytest.raises(ValueError, match="source_energy_mev"):
        _local(source_energy_mev=energy)
    assert physics.runs == 0


@both_paths
@pytest.mark.parametrize("kelvin", [700.0, 850.0, 874.25])
def test_requested_temperature_is_interpolated(physics, run, kelvin):
    # Without interpolation OpenMC aborts unless the library holds a table close to this temperature.
    run(kelvin=kelvin)
    assert physics.temperature == (kelvin, "interpolation")


@both_paths
def test_missing_heating_data_stops_before_the_simulation(physics, run):
    # OpenMC itself would score this isotope as zero without any message.
    physics.reactions["Be9"].remove(HEATING_LOCAL_MT)
    with pytest.raises(RuntimeError, match="Be9") as error:
        run()
    assert "Li6" not in str(error.value)
    assert physics.runs == 0


@both_paths
def test_isotope_absent_from_the_library_is_named(physics, run):
    del physics.reactions["F19"]
    with pytest.raises(RuntimeError, match="F19"):
        run()
    assert physics.runs == 0


@pytest.mark.parametrize("field", ["heat_transport_efficiency", "neutron_leakage"])
def test_remote_result_without_a_score_is_not_filled_in(field):
    result = {
        "status": "completed",
        "tbr": 1.1,
        "heat_transport_efficiency": 1.02,
        "neutron_leakage": 0.154,
    }
    del result[field]
    backend = GlobusNeutronicsBackend(endpoint_id="test-endpoint")
    backend._executor = MagicMock()
    backend._executor.submit.return_value.result.return_value = result
    with pytest.raises(KeyError, match=field):
        backend.run_transport({"thickness_cm": 50}, 14.1, 10, 0.3, 900.0, None)


def test_pareto_plot_accepts_real_leakage():
    pytest.importorskip("matplotlib").use("Agg")
    from src.plotting import plot_pareto_front

    leakages = (0.0, 0.05, 0.1, 0.154, 1.37)
    axes = plot_pareto_front(
        {
            "pareto_front": [
                {"scores": {"tbr": 1.0 + i / 100, "heat_transport": 1.0 - i / 100, "neutron_leakage": leak}}
                for i, leak in enumerate(leakages)
            ]
        }
    )
    sizes = np.concatenate([points.get_sizes() for points in axes.collections])
    assert sorted(sizes) == pytest.approx([75, 75, 75, 225, 375])
