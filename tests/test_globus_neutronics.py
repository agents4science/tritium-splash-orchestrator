"""Geometry created locally must survive the remote OpenMC submission."""

from unittest.mock import Mock

from src.backends.globus_neutronics import GlobusNeutronicsBackend


def test_geometry_carries_thickness_to_transport():
    backend = GlobusNeutronicsBackend(endpoint_id="test-endpoint")
    backend._executor = Mock()
    geometry = backend.create_geometry(
        geometry_type="cylindrical_blanket", inner_radius_cm=100, thickness_cm=37, material="FLiBe"
    )
    geometry["geometry_id"] = "test-geometry"  # NeutronicsAgent adds this before transport.
    assert geometry["volume_cm3"] > 0
    backend.run_transport_async(
        geometry=geometry,
        source_energy_mev=14.1,
        particles=10,
        li6_enrichment=0.3,
        temperature_k=900,
        neutron_multiplier=None,
    )
    assert backend._executor.submit.call_args.kwargs["blanket_thickness_cm"] == 37
