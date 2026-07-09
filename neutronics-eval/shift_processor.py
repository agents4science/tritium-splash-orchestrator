
import h5py as h5
import numpy as np
from scipy.interpolate import RegularGridInterpolator

class ShiftFlibeProcessor:

    def __init__(self, filename):

        # Read data from HDF5 file
        with h5.File(filename, 'r') as h5f:

            # Scalars
            self.num_cells = h5f['num_cells'][()]
            self.num_nuclides = h5f['num_nuclides'][()]
            self.num_enrichments = h5f['num_enrichments'][()]
            self.num_multipliers = h5f['num_multipliers'][()]
            self.source_strength = h5f['source_strength'][()]
            self.irr_time = h5f['irradiation_time'][()]

            # 1-D arrays
            self.cell_edges = np.array(h5f['cell_edges'][:])
            self.beryllium_multipliers = np.array(h5f['beryllium_multipliers'][:])
            self.lithium6_enrichments = np.array(h5f['lithium6_enrichments'][:])
            self.nuclides = np.array(h5f['nuclide_list'][:])
            self.volumes = np.array(h5f['cell_volumes'][:])

            # Multi-D arrays
            self.flux = np.array(h5f['flux'][:])
            self.number_density = np.array(h5f['number_density'][:])

        # Compute Tritium ratio
        self.compute_tritium_ratio()

    # Compute index in nuclide list corresponding to a particular ZAID
    def nuclide_index(self, zaid):
        return self.nuclides.tolist().index(zaid)

    # Compute index in cell edge list corresponding to a position
    def cell_index(self, position):
        return np.searchsorted(self.cell_edges, position)

    # Compute ratio of Tritium atoms produced to source neutrons
    def compute_tritium_ratio(self):
        # Total number of incident neutrons
        incident_neutrons = self.source_strength * self.irr_time

        # Total number of Tritium atoms in each region
        tritium_zaid = 1003
        tritium_idx = self.nuclides.tolist().index(tritium_zaid)
        tritium_density = self.number_density[tritium_idx, :, :, :]

        # Compute ratio of Tritium atoms to source neutrons
        self.tritium_ratio = np.zeros([self.num_enrichments, self.num_multipliers])
        for li in range(self.num_enrichments):
            for be in range(self.num_multipliers):
                tritium_atoms = np.dot(tritium_density[:, li, be], self.volumes)
                self.tritium_ratio[li, be] = tritium_atoms / incident_neutrons

    # Interpolate flux on enrichment and multiplier
    def flux_interp(self, x_coord, li6, be_mult):
        cell = np.searchsorted(self.cell_edges, x_coord)
        flux_cell = self.flux[cell, :, :]

        # Build interpolator
        interp = RegularGridInterpolator((self.lithium6_enrichments, self.beryllium_multipliers), flux_cell)
        return interp((li6, be_mult))

    # Interpolate on Lithium-6 enrichment and Beryllium multiplier for a given nuclide (ZAID) and cell
    def zaid_cell_interp(self, zaid, position, li6, be_mult):
        zaid_idx = self.nuclide_index(zaid)
        cell = self.cell_index(position)

        # Piecewise constant in space based on spatial cell
        cell_nd = self.number_density[zaid_idx, cell, :, :]

        # Build interpolator
        interp = RegularGridInterpolator((self.lithium6_enrichments, self.beryllium_multipliers), cell_nd)
        return interp((li6, be_mult))

    # Interpolate Tritium ratio over enrichment and multiplier
    def tritium_ratio_interp(self, li6, be_mult):
        # Build interpolator
        interp = RegularGridInterpolator((self.lithium6_enrichments, self.beryllium_multipliers), self.tritium_ratio)
        return interp((li6, be_mult))
