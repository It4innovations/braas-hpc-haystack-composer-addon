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
"""Add-on preferences of BRaaS-HPC-HayStack Composer."""

import bpy

# Package name of the add-on; it is also the key of its entry in
# bpy.context.preferences.addons (also when installed as an extension).
ADDON_NAME = __package__ or 'braas_hpc_haystack_composer'

#######################HayStackPreferences#########################################
class HayStackPreferences(bpy.types.AddonPreferences):
    """Preferences: switch between local and remote (HPC cluster) file paths."""
    bl_idname = ADDON_NAME

    haystack_remote: bpy.props.BoolProperty(
        name="Remote Paths",
        default=False,
        description="Use remote paths on the HPC cluster (browsed via the BRaaS-HPC add-on) instead of local files; "
                    "nodes then show and generate their remote path fields"
    ) # type: ignore

    def draw(self, context):
        layout = self.layout

        box = layout.box()
        box.label(text='Remote/Local:')
        col = box.column()
        col.prop(self, 'haystack_remote')


def ctx_preferences():
    """Returns bpy.context.preferences."""
    return bpy.context.preferences

def preferences() -> HayStackPreferences:
    """Returns the preferences of this add-on."""
    return ctx_preferences().addons[ADDON_NAME].preferences

def register():
    bpy.utils.register_class(HayStackPreferences)

def unregister():
    bpy.utils.unregister_class(HayStackPreferences)
