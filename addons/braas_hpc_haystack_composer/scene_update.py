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
"""Replacing the scene of a running hsBlender (Apply Scene).

The command of the hsBlender node (<tree>_command_tree.cmd) starts the server on
the cluster. "Apply Scene" writes the options and data URLs of the whole tree
into the text block <tree>_command_scene.cmd and selects it as the Command
Script of the BRaaS-HPC-RenderEngine add-on, which sends it to the server
whenever it changes. The server (SceneServer of hayStack, viewer/blender) makes
the new scene and replaces the current one, so any nodes and links can be
added, removed or changed.

The text (see SceneServer.h):

  # braas-hpc-scene haystack size=<bytes> hash=<FNV-1a> reload=<n> release_first=<0|1>
  # xf <lower> <upper> <base density> <number of colors> <r g b a> ...
  <one command line argument per line>

The transfer function is a part of the text when its node has a material: the
.xf file need not be uploaded. Size and hash are those of the text after the
first line; the server ignores a text that is not complete.

Some settings (port, head node, single GPU) are used only when the server
starts, and the scene of the native backend cannot be replaced.
restart_reasons() compares them with the command the server was started with
(known from the BRaaS-HPC-Interactive add-on).
"""

import shlex
import textwrap
import time

import bpy
from bpy.props import BoolProperty, FloatProperty, IntProperty, PointerProperty

from . import haystack_nodes

SCENE_MARK = "# braas-hpc-scene haystack"  # as SceneServer::isScene()
XF_OPTION = "-xf"

TIMER_INTERVAL = 0.5

# State of the automatic update: name of the tree -> (text, time when it was first seen)
_seen = {}
# Last message of a tree for the panel: name -> (message, is an error)
_messages = {}


##################################
# Text of the scene
##################################

def output_node(tree):
    """hsBlender node of the tree; raises ValueError without it"""
    for node in tree.nodes:
        if isinstance(node, haystack_nodes.HayStackRenderBRAASHPCNode):
            return node
    raise ValueError("The scene of a running server needs the hsBlender(BRaaS-HPC) node.")


def fnv1a(data):
    """64-bit FNV-1a hash of bytes"""
    value = 0xcbf29ce484222325
    for byte in data:
        value = ((value ^ byte) * 0x100000001b3) & 0xffffffffffffffff
    return value


def transfer_function_line(nodes, path):
    """'# xf' line with the material of the TransferFunction node whose file is
    path; None when there is no such node or it has no material"""
    for node in nodes:
        if (isinstance(node, haystack_nodes.HayStackTransferFunctionNode) and node.material is not None
                and node.get_file_path() == path):
            colors, domain, base_density = haystack_nodes.tf_material_values(node.material)
            values = [*domain, base_density]
            colors = [value for rgba in colors for value in rgba]
            return " ".join(["# xf", *(f"{v:.9g}" for v in values), str(len(colors) // 4),
                             *(f"{v:.6g}" for v in colors)])
    return None


def scene_arguments(tree):
    """(arguments, '# xf' line or None) of the scene; raises ValueError when the tree is not complete"""
    node = output_node(tree)
    if tree.haystack_version != haystack_nodes.HAYSTACK_VERSION_DEPLOYED:
        raise ValueError("The scene of a running server can be replaced only with hayStack mj/blender.")
    visited = set()
    arguments = [str(token) for token in tree.generate_command_tokens(node, visited)[1:]]
    for argument in arguments:
        if not argument.strip() or argument.startswith('#') or '\n' in argument or '\r' in argument:
            raise ValueError(f"'{argument}' cannot be an argument of hsBlender")
    xf = None
    if XF_OPTION in arguments:
        # the last one is used
        index = len(arguments) - 1 - arguments[::-1].index(XF_OPTION)
        xf = transfer_function_line(visited, arguments[index + 1])
    return arguments, xf


def scene_text(tree):
    """Text of <tree>_command_scene.cmd; raises ValueError when the tree is not complete"""
    arguments, xf = scene_arguments(tree)
    if '-native' in arguments:
        raise ValueError("The scene of the Native backend cannot be replaced: set Backend of the Properties "
                         "node to ANARI and start the server again.")
    settings = tree.haystack_scene_update
    body = "\n".join(([xf] if xf else []) + arguments)
    data = body.encode('utf-8')
    return (f"{SCENE_MARK} size={len(data)} hash={fnv1a(data):016x} reload={settings.reload} "
            f"release_first={int(settings.release_first)}\n{body}\n")


##################################
# Restart of the server
##################################

def running_command():
    """Command of the hsBlender that BRaaS-HPC-Interactive runs now; None when none runs or it is not known"""
    session = getattr(bpy.types.Scene, 'raas_interactive_session', None)
    try:
        if session is not None and session.is_running():
            command = getattr(session, 'command_text', None)
            return command if command and 'import pynari' not in command else None  # (not a pynari script)
    except Exception:
        pass
    return None


def server_settings(arguments):
    """Settings in command line arguments that are used only at the start of the server: label -> value"""
    def last(options, default):
        found = [argument for argument in arguments if argument in options]
        return found[-1] if found else default

    port = "7000"  # (default of hsBlender)
    for i, argument in enumerate(arguments[:-1]):
        if argument == '-port':
            port = arguments[i + 1]
    return {
        "Port": port,
        "Head node": last(('-nhn', '--no-head-node', '-hn', '-chn', '--head-node', '--create-head-node'), '-nhn')
                     in ('-hn', '-chn', '--head-node', '--create-head-node'),
        "Single GPU": any(argument in ('-sg', '--single-gpu', '-dp1', '-dpsg', '--data-parallel-single-gpu')
                          for argument in arguments),
        "Backend": "Native" if last(('-anari', '--hanari', '-native', '--native'), '-anari')
                   in ('-native', '--native') else "ANARI",
    }


def command_arguments(command):
    """Arguments of a command (bash)"""
    try:
        return shlex.split(command, comments=True)
    except ValueError:
        return command.split()


def restart_reasons(tree):
    """Why the server must be started again to use the settings of the tree; [] when it need not.

    The settings are compared with the command of the running server, or, when
    it was not started by BRaaS-HPC-Interactive, with the command generated last
    (<tree>_command_tree.cmd).
    """
    command = running_command()
    if command is None:
        block = bpy.data.texts.get(f"{tree.name}_command_tree.cmd")
        if block is None:
            return []
        command = block.as_string()
    try:
        new = server_settings([str(t) for t in tree.generate_command_tokens(output_node(tree))])
    except ValueError:
        return []  # (the tree is not complete)
    old = server_settings(command_arguments(command))
    return [f"{label}: {old[label]} -> {new[label]}" for label in new if old[label] != new[label]]


def draw_restart(layout, tree, short=False):
    """Show that the server must be started again (nothing when it need not)"""
    reasons = restart_reasons(tree)
    if not reasons:
        return
    if short:
        row = layout.row()
        row.alert = True
        row.label(text="Restart server", icon='ERROR')
        return
    box = layout.box()
    col = box.column(align=True)
    col.alert = True
    col.label(text="Restart server", icon='ERROR')
    for reason in reasons:
        for line in textwrap.wrap(reason, 42):
            col.label(text=line)
    col = box.column(align=True)
    if running_command() is None:
        col.label(text="(vs. the last generated command)")
    col.label(text="Generate Tree Code, then")
    col.label(text="start the server again")


##################################
# Apply
##################################

def scene_text_name(tree):
    return f"{tree.name}_command_scene.cmd"


def apply_scene(tree, context=None):
    """Write the scene of the tree into its text block and select it as the Command
    Script. Returns (name of the text block, whether the Command Script was set)."""
    return _send(tree, scene_text(tree), context or bpy.context)


def _send(tree, text, context):
    name = scene_text_name(tree)
    block = bpy.data.texts.get(name)
    if block is None or block.as_string() != text:
        block = haystack_nodes.write_text_block(name, text)
    settings = haystack_nodes.renderengine_server_settings(context.scene)
    if settings is None:
        return name, False
    if settings.command_script != block:
        settings.command_script = block
    return name, True


def _is_command_script(block, context):
    settings = haystack_nodes.renderengine_server_settings(context.scene)
    return settings is None or settings.command_script == block


def _set_message(tree, message, error=False):
    if _messages.get(tree.name) == (message, error):
        return
    _messages[tree.name] = (message, error)
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'NODE_EDITOR':
                area.tag_redraw()


def _auto_trees():
    return [tree for tree in bpy.data.node_groups
            if getattr(tree, 'haystack_scene_update', None) is not None and tree.haystack_scene_update.auto_apply]


def auto_apply_timer():
    """Apply the scene of the tree with Auto Apply when it did not change for the delay"""
    trees = _auto_trees()
    if not trees:
        _seen.clear()
        return None
    for tree in trees:
        try:
            text = scene_text(tree)
            seen = _seen.get(tree.name)
            if seen is None or seen[0] != text:
                _seen[tree.name] = (text, time.monotonic())
                continue
            block = bpy.data.texts.get(scene_text_name(tree))
            if block is not None and block.as_string() == text and _is_command_script(block, bpy.context):
                continue
            if time.monotonic() - seen[1] >= tree.haystack_scene_update.delay:
                _, sent = _send(tree, text, bpy.context)
                _set_message(tree, f"{'Sent' if sent else 'Written'} {time.strftime('%H:%M:%S')}")
        except Exception as e:
            # e.g. a file is not set while the tree is edited: the server keeps its scene
            _set_message(tree, str(e), error=True)
    return TIMER_INTERVAL


def _start_timer():
    if _auto_trees() and not bpy.app.timers.is_registered(auto_apply_timer):
        bpy.app.timers.register(auto_apply_timer, first_interval=TIMER_INTERVAL, persistent=True)


@bpy.app.handlers.persistent
def _load_post(*args):
    _seen.clear()
    _messages.clear()
    _start_timer()


##################################
# Properties, operators and panel
##################################

def _auto_apply_changed(self, context):
    if self.auto_apply:
        # There is one Command Script: one tree is applied automatically
        for tree in _auto_trees():
            if tree != self.id_data:
                tree.haystack_scene_update.auto_apply = False
    _start_timer()


class HAYSTACK_PG_scene_update(bpy.types.PropertyGroup):
    """Scene updates of a HayStack Composer tree"""

    auto_apply: BoolProperty(  # type: ignore
        name="Auto Apply",
        description="Apply the scene automatically after the tree or the transfer function material changed",
        default=False,
        update=_auto_apply_changed,
    )
    delay: FloatProperty(  # type: ignore
        name="Delay",
        description="Auto Apply waits until the tree has not changed for this time (seconds)",
        default=1.0,
        min=0.0,
        max=60.0,
    )
    release_first: BoolProperty(  # type: ignore
        name="Release Old Scene First",
        description="The server releases the current scene before it makes the new one. Needs less (GPU) memory "
                    "when large data is replaced, but nothing is rendered meanwhile (unchanged volumes stay)",
        default=False,
    )
    # Time of the last Reload Data: the server reads the data files again
    reload: IntProperty(default=0, options={'HIDDEN'})  # type: ignore


def _tree(context):
    space = context.space_data
    if space is None or space.type != 'NODE_EDITOR' or space.tree_type != haystack_nodes.HAYSTACK_TREE_TYPE:
        return None
    return space.edit_tree


class HAYSTACK_OT_apply_scene(bpy.types.Operator):
    """Send the whole scene to the running hsBlender, which replaces its scene by it
(nodes and links can be added, removed and changed)"""
    bl_idname = "haystack_composer.apply_scene"
    bl_label = "Apply Scene"
    bl_options = {'REGISTER'}

    reload: BoolProperty(  # type: ignore
        name="Reload Data",
        description="Make the whole scene again and read all data files again",
        default=False,
        options={'SKIP_SAVE'},
    )

    @classmethod
    def poll(cls, context):
        return _tree(context) is not None

    def execute(self, context):
        tree = _tree(context)
        settings = tree.haystack_scene_update
        if self.reload:
            settings.reload = max(settings.reload + 1, int(time.time()))
        try:
            name, sent = apply_scene(tree, context)
        except ValueError as e:
            _set_message(tree, str(e), error=True)
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        _set_message(tree, f"{'Sent' if sent else 'Written'} {time.strftime('%H:%M:%S')}")
        arguments, xf = scene_arguments(tree)
        if xf and XF_OPTION in arguments:
            # the server uses the values of the material, not the file
            index = len(arguments) - 1 - arguments[::-1].index(XF_OPTION)
            del arguments[index:index + 2]
        windows_paths = haystack_nodes.windows_path_tokens(arguments)
        if windows_paths:
            shown = ", ".join(windows_paths[:3]) + (", ..." if len(windows_paths) > 3 else "")
            self.report({'WARNING'}, f"The scene uses Windows paths ({shown}): they do not exist on the cluster "
                                     "(Linux). Enable Remote Paths in the add-on preferences and select the files "
                                     "on the cluster.")
        reasons = restart_reasons(tree)
        if reasons:
            self.report({'WARNING'}, f"Server restart needed: {'; '.join(reasons)}")
        if sent:
            self.report({'INFO'}, f"Scene '{name}' is the Command Script of BRaaS-HPC-RenderEngine; the running "
                                  "server gets it now, its messages (@scene) are in command.log of the job")
        else:
            self.report({'WARNING'}, f"Scene written into the text block '{name}'. BRaaS-HPC-RenderEngine is not "
                                     "enabled: the scene was not sent")
        return {'FINISHED'}


class HAYSTACK_PT_scene_update(bpy.types.Panel):
    """Update of the scene of the running hsBlender"""
    bl_label = "Running Server"
    bl_idname = "HAYSTACK_PT_scene_update"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "HAYSTACK"

    @classmethod
    def poll(cls, context):
        tree = _tree(context)
        return tree is not None and any(isinstance(node, haystack_nodes.HayStackRenderBRAASHPCNode)
                                        for node in tree.nodes)

    def draw(self, context):
        layout = self.layout
        tree = _tree(context)
        settings = tree.haystack_scene_update
        col = layout.column(align=True)
        col.operator(HAYSTACK_OT_apply_scene.bl_idname, icon='PLAY')
        col.operator(HAYSTACK_OT_apply_scene.bl_idname, text="Reload Data", icon='FILE_REFRESH').reload = True
        row = layout.row()
        row.prop(settings, "auto_apply")
        sub = row.row()
        sub.active = settings.auto_apply
        sub.prop(settings, "delay")
        layout.prop(settings, "release_first")
        draw_restart(layout, tree)
        message, error = _messages.get(tree.name, ("", False))
        if message:
            col = layout.column(align=True)
            for i, line in enumerate(textwrap.wrap(message, 42)):
                col.label(text=line, icon='BLANK1' if i else 'ERROR' if error else 'CHECKMARK')


##################################
# Registration
##################################

classes = (
    HAYSTACK_PG_scene_update,
    HAYSTACK_OT_apply_scene,
    HAYSTACK_PT_scene_update,
)


def register():
    """Register after haystack_nodes (adds a property to its tree)"""
    for cls in classes:
        bpy.utils.register_class(cls)
    haystack_nodes.HayStackComposerNodeTree.haystack_scene_update = PointerProperty(
        type=HAYSTACK_PG_scene_update, name="Scene Update")
    bpy.app.handlers.load_post.append(_load_post)


def unregister():
    if _load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_load_post)
    if bpy.app.timers.is_registered(auto_apply_timer):
        bpy.app.timers.unregister(auto_apply_timer)
    _seen.clear()
    _messages.clear()
    try:
        del haystack_nodes.HayStackComposerNodeTree.haystack_scene_update
    except AttributeError:
        pass
    for cls in reversed(classes):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass
