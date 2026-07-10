
import numpy as np
import matplotlib.pyplot as plt
from matplotlib import cm

# For now, this module file should exist in same location as script
from shift_processor import ShiftFlibeProcessor


# Load data
processor = ShiftFlibeProcessor('neutronics_isotopics.h5')

#
# EXAMPLE 1: Plot neutron flux data
#

# Get data from processor
num_cells = processor.num_cells
cell_edges = processor.cell_edges
flux = processor.flux

# Average edge value to get cell centers
cell_centers = 0.5 * (cell_edges[1:] + cell_edges[:-1])

# Choose one Beryllium multiplier
multiplier_idx = 1 # Corresponds to nominal Beryllium

# Plot curve for each Lithium-6 enrichment
for idx, li_enr in enumerate(processor.lithium6_enrichments):
    plt.plot(cell_centers, flux[:, idx, multiplier_idx], label="Lithium-6 enrichment: {:.0f}%".format(100 * li_enr))

plt.xlabel('Spatial position (cm)')
plt.ylabel(r'Neutron flux (n/cm$^2$-s)')
plt.gca().set_yscale('log')
plt.legend()
plt.title('Neutron flux with nominal Beryllium density')
plt.savefig('flux_vs_enrichment.png')


#
# EXAMPLE 2: Plot number density for a particular nuclide
#

zaid = 8016
position = 15.0

# Compute index of this zaid
zaid_idx = processor.nuclide_index(zaid)
cell = processor.cell_index(position)

# Get number density for this nuclide
nd = processor.number_density[zaid_idx, cell, :, :]

# Plot surface of number density as function of enrichment and beryllium multiplier
fig, ax = plt.subplots(subplot_kw={"projection": "3d"})
X, Y, = np.meshgrid(processor.lithium6_enrichments, processor.beryllium_multipliers)
ax.plot_surface(X, Y, nd, vmin=nd.min(), cmap=cm.Blues)
ax.set_xlabel('Lithium-6 enrichment')
ax.set_ylabel('Beryllium multiplier')
ax.set_zlabel('Number density')
plt.title('Number density for ZAID {} at x={}'.format(zaid, position))
ax.view_init(30, 30, 0)
plt.savefig('nuclide_density.png')


#
# EXAMPLE 3: Plot interpolated Tritium ratio as a function of Lithium-6 enrichment and Beryllium multiplier
#

# Set grid of enrichment and multiplier points to interpolate to
enrichment_grid = np.linspace(0.07, 1.0, 100)
multiplier_grid = np.linspace(0.9, 1.4, 100)
X, Y = np.meshgrid(enrichment_grid, multiplier_grid, indexing='ij')

# Use module to perform interpolation
trit_ratio = processor.tritium_ratio_interp(X, Y)

# Plot surface
fig, ax = plt.subplots(subplot_kw={"projection": "3d"})
ax.plot_surface(X, Y, trit_ratio, vmin=trit_ratio.min(), cmap=cm.Blues)
plt.xlabel('Lithium-6 enrichment')
plt.ylabel('Beryllium multiplier')
plt.title('Tritium production ratio')
plt.savefig('tritium_ratio_interpolated.png')




