#####################################################################################################################
# Copyright(C) 2011-2025 IT4Innovations National Supercomputing Center, VSB - Technical University of Ostrava
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful, but
# WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
# General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.
#
# (c) IT4Innovations, VSB-TUO
#####################################################################################################################
"""BRaaS-HPC-HayStack Composer: node editor for composing HayStack command lines.

Modules:
    haystack_pref  - add-on preferences (local/remote file paths)
    haystack_nodes - node tree, nodes, panels and operators generating the command
"""

bl_info = {
    "name": "BRaaS-HPC-HayStackComposer",
    "author": "Milan Jaros, Petr Strakos, Lubomir Riha",
    "description": "Node-based composer of HayStack rendering commands",
    "blender": (5, 2, 0),
    "version": (5, 2, 0),
    "location": "Node Editor > HayStack Composer",
    "warning": "",
    "doc_url": "https://github.com/It4innovations/braas-hpc-haystack-composer-addon",
    "category": "Render"
}
#####################################################################################################################

def register():
    """Registers the preferences first, then the node tree, nodes and UI."""
    from . import haystack_pref
    from . import haystack_nodes
    from . import scene_update

    haystack_pref.register()
    haystack_nodes.register()
    scene_update.register()

def unregister():
    """Unregisters in reverse order; a failure of one module does not skip the other."""
    from . import haystack_pref
    from . import haystack_nodes
    from . import scene_update

    for module in (scene_update, haystack_nodes, haystack_pref):
        try:
            module.unregister()
        except RuntimeError as e:
            print(f"BRaaS-HPC-HayStackComposer: unregister of {module.__name__} failed: {e}")
