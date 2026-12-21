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
"""Node tree, nodes, panels and operators of the HayStack Composer.

Every node implements ``generate_code()`` returning a list of command line
tokens; the tree concatenates the tokens of all nodes linked to the render
(output) node into one HayStack command written to a Blender text block
(options first, then the data URLs of the content nodes).

The syntax follows hayStack viewer/main.cpp, viewer/blender/blender.cpp and
viewer/DataLoader.cpp of the branches mj/blender and mj/blender_cycles.
"""

import bpy

from bpy.types import NodeTree, Node, NodeSocket, Panel, Operator, PropertyGroup, UIList, Object, Material, Scene
from bpy.utils import register_class, unregister_class
from nodeitems_utils import NodeCategory, NodeItem, register_node_categories, unregister_node_categories
from bpy.props import (StringProperty, FloatProperty, FloatVectorProperty, IntProperty, BoolProperty, EnumProperty, PointerProperty, CollectionProperty, IntVectorProperty)

import math
import platform
import posixpath
import re
import shlex
import struct
import sys

from mathutils import Vector

from . import haystack_pref

HAYSTACK_TREE_TYPE = 'HayStackComposerTreeType'

def iter_haystack_spaces(context):
    """Yields all node editor spaces (in all windows) showing a HayStack Composer tree."""
    wm = getattr(context, 'window_manager', None)
    if wm is None:
        return
    for window in wm.windows:
        screen = window.screen
        if screen is None:
            continue
        for area in screen.areas:
            if area.type != 'NODE_EDITOR':
                continue
            for space in area.spaces:
                if space.type == 'NODE_EDITOR' and space.tree_type == HAYSTACK_TREE_TYPE:
                    yield space

def write_text_block(text_name, code):
    """Writes code into the text block text_name (created if missing, cleared otherwise)."""
    text = bpy.data.texts.get(text_name)
    if text is None:
        text = bpy.data.texts.new(text_name)
    else:
        text.clear()
    text.write(code)
    return text

##################################
# hayStack versions and resource specifiers (URLs)
##################################

# hayStack branches the command line is generated for (tree property 'haystack_version').
# BLENDER: mj/blender, deployed on the cluster (hsBlender knows -dp/-dr/-sg/-cm/--ambient/--no-bg/-native
#          and nvdb:// (deployed with the NanoVDB patch haystack_blender_nanovdb.patch),
#          aborts with more than one MPI rank when none of -ndg/-dp/-dr is given).
# BLENDER_CYCLES: mj/blender_cycles (newer; adds gadget://, but its hsBlender
#          knows none of the options above except -native (with the NanoVDB fix patch),
#          ignores -env, and speaks the old hayStack add-on TCP protocol (HsDataRender/
#          HsDataState), not the one of braas-hpc-renderengine: it does not work with
#          BRaaS-HPC interactive rendering).
HAYSTACK_VERSION_DEPLOYED = 'BLENDER'
HAYSTACK_VERSION_NEWER = 'BLENDER_CYCLES'

haystack_version_items = [
    (HAYSTACK_VERSION_DEPLOYED, "mj/blender (deployed)", "hayStack branch mj/blender, the version deployed on the cluster (with NanoVDB nvdb:// support)"),
    (HAYSTACK_VERSION_NEWER, "mj/blender_cycles (newer)", "hayStack branch mj/blender_cycles: adds gadget://, "
        "its hsBlender has no -dp/-dr/-sg/-cm/--ambient/--no-bg and ignores -env. "
        "Its hsBlender uses the old hayStack TCP protocol and does NOT work with BRaaS-HPC interactive "
        "(braas-hpc-renderengine); use it for offline rendering (hsOffline)"),
]

# DataLoader::addContent() checks these (case-sensitive) endings of an argument before it parses
# the type:// URL: an argument ending with one of them is loaded by that loader, whatever its type.
HAYSTACK_DISPATCH_EXTENSIONS = {
    '.umesh': None,
    '.obj': None,
    '.caps': 'capsules',
    '.vmdcyls': 'vmdcyls',
    '.vmdspheres': 'vmdspheres',
    '.vmdmesh': 'vmdmesh',
    '.rgbtris': 'rgbtris',
    '.mini': None,
    '.hsmesh': 'hsmesh',
    '.raw': 'raw',
    '.tamr': 'tamr',
}

# Key appended to a URL without keys that would otherwise be dispatched by its extension
# (e.g. 'cylinders://x.raw'); loaders ignore keys they do not know.
HAYSTACK_DISPATCH_GUARD = ":nodispatch=1"

# Options choosing the data mode; hayStack (mj/blender) aborts with more than one rank without one of them.
HAYSTACK_DATA_MODE_OPTIONS = ("-ndg", "-dp", "--data-parallel", "-dr", "--data-replicated",
                              "-dp1", "-dpsg", "--data-parallel-single-gpu")

def is_remote():
    """True when remote (cluster) paths are used instead of local files."""
    return haystack_pref.preferences().haystack_remote

def replace_drive_substrings(path):
    """On Windows (local paths), writes the drive colon as '$' ('C:/x' -> 'C$/x').

    ':' separates the keys of a hayStack URL; the Windows build of hayStack turns
    the first '$' of the path back into ':' (ResourceSpecifier). Remote (cluster)
    paths are returned unchanged.
    """
    if platform.system() == 'Windows' and not is_remote():
        return re.sub(r"^([a-zA-Z]):", r"\1$", path)
    return path

def format_float(value, digits=6):
    """Short text of a float property value (0.1 instead of 0.10000000149011612)."""
    value = round(float(value), digits)
    # no '-0.0' from rounding errors (e.g. of rotation matrices)
    return repr(value if value != 0.0 else 0.0)

def format_floats(values, digits=6):
    """Comma separated floats (hayStack vec3f/vec2f key values)."""
    return ",".join(format_float(v, digits) for v in values)

def haystack_url(type_name, path, parts=None, keys=()):
    """Builds a hayStack resource specifier type://[N@]path[:key=value]* (one argument).

    keys is a sequence of (key, value) pairs. Raises ValueError for paths hayStack cannot parse.
    """
    path = replace_drive_substrings(str(path))
    if not path:
        raise ValueError("no file set")
    if ':' in path:
        raise ValueError(f"path '{path}' must not contain ':' (it separates the keys of a hayStack URL)")
    # hayStack takes the text before the first '@' as the number of parts
    if parts is None and '@' in path:
        parts = 1

    url = type_name + "://"
    if parts is not None:
        url += "%d@" % parts
    url += path
    for key, value in keys:
        url += ":%s=%s" % (key, value)

    # A URL without keys ending with a known extension would be loaded by that
    # extension's loader (e.g. cylinders://x.raw as a RAW volume): add a key.
    if not keys:
        for ext, ext_type in HAYSTACK_DISPATCH_EXTENSIONS.items():
            if url.endswith(ext) and ext_type != type_name:
                url += HAYSTACK_DISPATCH_GUARD
                break
    return url

def check_extension(path, ext):
    """Checks a file hayStack recognizes by its (case-sensitive, lower-case) extension."""
    if not path:
        raise ValueError("no file set")
    if path.startswith('-'):
        raise ValueError(f"'{path}' starts with '-', hayStack would read it as an option")
    if path.endswith(ext):
        return path
    if path.lower().endswith(ext):
        raise ValueError(f"'{path}': hayStack recognizes only the lower-case extension '{ext}', rename the file")
    raise ValueError(f"'{path}' must end with '{ext}'")

##################################
# Timer for Auto Code Generation
##################################

def auto_generate_timer():
    """Timer function to automatically generate code for selected node"""
    for space in iter_haystack_spaces(bpy.context):
        tree = space.edit_tree
        if tree and hasattr(tree, 'auto_generate_code') and tree.auto_generate_code:
            active_node = tree.nodes.active
            if active_node and hasattr(active_node, 'auto_generate_node_code'):
                try:
                    active_node.auto_generate_node_code(bpy.context)
                except Exception as e:
                    print(f"Auto-generate error: {str(e)}")

            # Return interval based on FPS setting
            return 1.0 / max(1, tree.auto_generate_code_fps)

    # Check again in 0.5 seconds if no active tree found
    return 0.5

#####################################################################################################################

# Define a custom node tree type
class HayStackComposerNodeTree(NodeTree):
    """Node tree composing a HayStack command line"""
    bl_idname = 'HayStackComposerTreeType'
    bl_label = 'HayStack Composer'
    bl_icon = 'NODETREE'

    auto_generate_code_fps: IntProperty(  # type: ignore
        name="Auto Generate Code FPS",
        min=1,
        max=30,
        default=10,
        description="Set FPS for auto-generating code when enabled"
    )

    def _update_auto_generate_code(self, context):
        """Start or stop the timer when auto-generate is toggled"""
        if self.auto_generate_code:
            # Start timer if not already running
            if not bpy.app.timers.is_registered(auto_generate_timer):
                bpy.app.timers.register(auto_generate_timer, first_interval=0.1)
        else:
            # Stop timer
            if bpy.app.timers.is_registered(auto_generate_timer):
                bpy.app.timers.unregister(auto_generate_timer)
    
    auto_generate_code: BoolProperty(  # type: ignore
        name="Auto Generate Code",
        default=False,
        description="Automatically generate code when selected node values change",
        update=_update_auto_generate_code
    )

    haystack_version: EnumProperty(  # type: ignore
        name="hayStack Version",
        description="hayStack branch the command line is generated for (options and loaders differ)",
        items=haystack_version_items,
        default=HAYSTACK_VERSION_DEPLOYED,
    )

    def generate_command_tokens(self, render_node=None, visited=None):
        """Returns the command line tokens (render node path, options, then content URLs).

        render_node is the render (output) node the command is generated for;
        by default the first one of the tree. The nodes of the command are added
        to visited (a set) when it is given.
        """
        # Find render node
        if render_node is None:
            for node in self.nodes:
                if isinstance(node, HayStackRenderBaseNode):
                    render_node = node
                    break

        if render_node is None:
            raise ValueError("No Render node found in the node tree.")

        options = []
        contents = []
        self._generate_node_code(render_node, set() if visited is None else visited, options, contents)

        # hayStack (mj/blender) aborts with more than one MPI rank when no data mode
        # is given (e.g. no Properties node): default to data parallel.
        if self.haystack_version == HAYSTACK_VERSION_DEPLOYED and not any(t in HAYSTACK_DATA_MODE_OPTIONS for t in options):
            options.append("-dp")

        # Options go first: hayStack applies e.g. --default-radius only to the
        # content given after it on the command line.
        return [render_node.get_file_path()] + options + contents

    def generate_command_code(self):
        """Generate executable command code from the node tree"""
        tokens = self.generate_command_tokens()
        # Windows paths of the last generated command (see HAYSTACK_OT_generate_code_tree)
        LAST_WINDOWS_PATHS[self.name] = windows_path_tokens(tokens)

        # Tokens quoted for bash (command.sh on the cluster), see command_line()
        final_command = " " + command_line(tokens) + " "

        # Create or get text block
        text_name = f"{self.name}_command_tree.cmd"
        write_text_block(text_name, final_command)

        return text_name

    def _generate_node_code(self, node, visited, options, contents):
        """Recursively collects the tokens of a node and its inputs into options and contents"""
        if node in visited or not hasattr(node, 'generate_code'):
            return

        visited.add(node)

        # Generate command for input nodes first
        for input_socket in node.inputs:
            if input_socket.is_linked:
                for link in input_socket.links:
                    from_node = link.from_node
                    self._generate_node_code(from_node, visited, options, contents)

        # Generate code for this node (errors name the node)
        try:
            tokens = node.generate_code()
        except ValueError as e:
            raise ValueError(f"{node.name}: {e}") from e

        if getattr(node, 'hs_content', False):
            contents.extend(tokens)
        else:
            options.extend(tokens)

# Define a custom node socket type
class HayStackCommandSocket(NodeSocket):
    """Command line tokens passed from a node to the render (output) node"""
    bl_idname = 'HayStackCommandSocketType'
    bl_label = 'HayStack Data Node Socket'

    # Optional: Tooltip for the socket
    def draw(self, context, layout, node, text):
        layout.label(text=text)  # Draw the socket label

    # Optional: Template drawing (for more complex layouts)
    def draw_color(self, context, node):
        return (1.0, 0.4, 0.216, 1.0)  # Define the color of the socket

# Node
class HayStackBaseNode(Node):
    """Base class of all HayStack Composer nodes.

    Subclasses add their sockets in initNode() and return their command line
    tokens from generate_code(). Nodes with a file/directory have a local
    (file_path/dir_path) and a remote (file_path_remote/dir_path_remote)
    variant; the add-on preference haystack_remote selects which one is used.
    """
    bl_idname = 'HayStackBaseNodeType'
    bl_label = 'BaseNode'
    bl_description = 'BaseNode'

    # True for data (content) nodes: their URLs are put after all options
    hs_content = False

    def haystack_version(self):
        """hayStack version (branch) selected in the node tree."""
        return getattr(self.id_data, 'haystack_version', HAYSTACK_VERSION_DEPLOYED)

    def require_version(self, version, what):
        """Raises ValueError when 'what' is not supported by the selected hayStack version."""
        if self.haystack_version() != version:
            name = dict((i[0], i[1]) for i in haystack_version_items)[version]
            raise ValueError(f"{what} needs hayStack {name}; change 'hayStack' in the HAYSTACK Composer panel (sidebar, HAYSTACK tab)")

    @classmethod
    def poll(cls, ntree):
        # HayStack nodes can only be added to HayStack Composer trees.
        return ntree.bl_idname == HAYSTACK_TREE_TYPE

    def init(self, context):
        self.width = 200 # Optionally adjust the default width of the node
        self.initNode(context)

    def update(self):
        pass

    def initNode(self, context):
        pass

    def generate_code(self):
        """Override in subclasses to generate command line code"""
        return []

    def get_file_path(self):
        if haystack_pref.preferences().haystack_remote:
            return str(self.file_path_remote)
        else:
            return str(bpy.path.abspath(self.file_path))
        
    def draw_file_path(self, layout):
        row = layout.column(align=True)
        if haystack_pref.preferences().haystack_remote:
            row.prop(self, "file_path_remote")
        else:
            row.prop(self, "file_path")

    def get_dir_path(self):
        if haystack_pref.preferences().haystack_remote:
            return str(self.dir_path_remote)
        else:
            return str(bpy.path.abspath(self.dir_path))
        
    def draw_dir_path(self, layout):
        row = layout.column(align=True)
        if haystack_pref.preferences().haystack_remote:
            row.prop(self, "dir_path_remote")
        else:
            row.prop(self, "dir_path")

    def generate_code_interactive(self, auto_gen_enabled=False):
        """Returns the lines 'Generate Node Code' writes for this node.

        By default one line with the command line tokens of this node
        (generate_code()); render nodes return the whole command they end.
        Raises ValueError (naming the node) when the tokens cannot be generated.
        """
        try:
            tokens = self.generate_code()
        except ValueError as e:
            raise ValueError(f"{self.name}: {e}") from e
        return [command_line(tokens)]

    def auto_generate_node_code(self, context):
        """Callback to auto-generate code when properties change"""
        # Get the node tree
        if not hasattr(self, 'id_data'):
            return
        
        tree = self.id_data
        if not tree or not hasattr(tree, 'auto_generate_code'):
            return
        
        # Only proceed if auto-generate is enabled and this node is active
        if not tree.auto_generate_code:
            return
        
        # Check if this node is the active node in any node editor
        for space in iter_haystack_spaces(context):
            if space.edit_tree == tree and space.edit_tree.nodes.active == self:
                # Generate code for the selected node
                code_lines = []

                try:
                    node_code = self.generate_code_interactive(auto_gen_enabled=True)
                    code_lines.extend(node_code)
                except Exception as e:
                    # Nodes have no report(); errors go to the console.
                    print(f"Error generating code for node '{self.name}': {str(e)}")
                    return

                code = "\n".join(code_lines)

                # Create or get text block
                write_text_block(f"{tree.name}_command_node.cmd", code)

                return


# def update_property(self, context):
#     self.update()

######################################################PANEL######################################################################
# def haystack_update_remote_files(self, context):
#     print(context.scene.haystack_remote_path)
#     #bpy.ops.haystack.update_remote_files()

class HAYSTACK_OT_GenerateCodeNode(Operator):
    """Generate the command line tokens of the active node only (for a render node: the whole command it ends)"""
    bl_idname = "haystack_composer.generate_code_node"
    bl_label = "Generate Node Code"
    bl_options = {'REGISTER', 'UNDO'}
    
    @classmethod
    def poll(cls, context):
        space = context.space_data
        if space is None or space.type != 'NODE_EDITOR' or space.tree_type != HAYSTACK_TREE_TYPE:
            return False
        tree = space.edit_tree
        return tree and tree.nodes.active is not None
    
    def execute(self, context):
        tree = context.space_data.edit_tree
        if not tree:
            self.report({'ERROR'}, "No active node tree")
            return {'CANCELLED'}
        
        node = tree.nodes.active
        if not node:
            self.report({'ERROR'}, "No active node selected")
            return {'CANCELLED'}
        
        # Check if node has generate_code method
        if not hasattr(node, 'generate_code'):
            self.report({'ERROR'}, f"Node '{node.name}' does not support code generation")
            return {'CANCELLED'}
        
        # Generate code for the selected node
        code_lines = []
        
        try:
            node_code = node.generate_code_interactive(auto_gen_enabled=True)
            code_lines.extend(node_code)
        except Exception as e:
            self.report({'ERROR'}, f"Error generating code: {str(e)}")
            return {'CANCELLED'}
        
        code = "\n".join(code_lines)

        # Create or get text block
        text_name = f"{tree.name}_command_node.cmd"
        write_text_block(text_name, code)

        self.report({'INFO'}, f"Generated code for node '{node.name}' in text block '{text_name}'")
        return {'FINISHED'}

def find_braas_hpc_module():
    """Returns the BRaaS-HPC add-on package, or None if it is not available.

    Supports the legacy add-on module name 'braas_hpc' and an extension
    install ('bl_ext.<repository>.braas_hpc').
    """
    module = sys.modules.get('braas_hpc')
    if module is None:
        for name, mod in list(sys.modules.items()):
            if name.startswith('bl_ext.') and name.endswith('.braas_hpc'):
                return mod
        try:
            import braas_hpc as module
        except ImportError:
            return None
    return module

def shell_quote_path(path):
    """Quotes a remote path for the POSIX shell; a leading '~/' stays unquoted for home expansion."""
    path = str(path)
    if path == '~':
        return path
    if path.startswith('~/'):
        rest = path[2:]
        return '~/' + shlex.quote(rest) if rest else '~/'
    return shlex.quote(path)

# hayStack resource specifier with a home relative path: type://[N@]~/path...
_URL_HOME_RE = re.compile(r"^([A-Za-z][\w.+-]*://(?:[0-9]+@)?)~/(.*)$", re.S)

def shell_word(token):
    """One command line token as a word for bash (command.sh runs on the cluster).

    Paths with spaces or shell characters are quoted; a leading '~/' and the
    '~/' of a hayStack URL (raw://~/x.raw) become the home directory.
    """
    token = str(token)
    m = _URL_HOME_RE.match(token)
    if m:
        return shlex.quote(m.group(1)) + '"$HOME"/' + (shlex.quote(m.group(2)) if m.group(2) else "")
    return shell_quote_path(token)

def command_line(tokens):
    """Joins the command line tokens.

    The command runs with bash on the cluster (remote paths, or Blender on
    Linux/macOS): each token is quoted for the shell. With local Windows paths
    (the Windows build of hayStack) the tokens are joined unchanged.
    """
    if platform.system() == 'Windows' and not is_remote():
        return " ".join(str(t) for t in tokens)
    return " ".join(shell_word(t) for t in tokens)

# Windows path in a command line token: drive letter ('C:/', 'C:\', 'C$/' written
# by replace_drive_substrings()), also inside a URL (raw://C$/x.raw), or UNC
_WINDOWS_PATH_RE = re.compile(r"(^|://(?:[0-9]+@)?)(?:[A-Za-z][:$][\\/]|\\\\)")

def windows_path_tokens(tokens):
    """Tokens with Windows paths: they do not exist on the cluster (Linux)."""
    return [str(t) for t in tokens if _WINDOWS_PATH_RE.search(str(t))]

# Windows path tokens of the last generate_command_code() of each tree (name -> tokens)
LAST_WINDOWS_PATHS = {}

# Entry names of HAYSTACK_OT_update_remote_files that just list the current remote path again
# ('/' is the operator default, used by the 'Update remote files' button).
REMOTE_REFRESH_NAMES = ("", "/", ".")

def remote_dir(path):
    """Remote (POSIX) directory path ending with exactly one '/' (repeated '/' collapsed; '' -> '/')."""
    path = re.sub(r"/{2,}", "/", str(path).strip())
    if not path:
        return "/"
    return path if path.endswith("/") else path + "/"

def join_remote_path(base, name, is_directory=True):
    """Joins the remote directory base and an entry name of the remote listing.

    '..' goes one directory up, '', '/' and '.' keep base (refresh); directories
    end with '/'. Repeating a refresh gives the same path.
    """
    base = remote_dir(base)
    name = str(name)
    if name in REMOTE_REFRESH_NAMES:
        return base
    if name == "..":
        parent = posixpath.dirname(base.rstrip("/"))
        return remote_dir(parent)
    if is_directory:
        return remote_dir(base + name.lstrip("/"))
    return base + name.lstrip("/")

class HAYSTACK_OT_update_remote_files(Operator):
    """Browse the remote file system of the cluster selected in the BRaaS-HPC add-on"""
    bl_idname = 'haystack_composer.update_remote_files'
    bl_label = 'Update remote files'

    name : StringProperty(
        default="/",
        description="Entry of the remote listing to open ('..' = parent directory, '/' = list the Remote path again)",
        ) # type: ignore

    is_directory : BoolProperty(
        default=True
        ) # type: ignore

    def execute(self, context):
        pref = haystack_pref.preferences()
        scene = context.scene

        if self.is_directory:
            # The SSH connection is provided by the BRaaS-HPC add-on; check it first,
            # so the current listing is kept when it is not available.
            braas_hpc = find_braas_hpc_module()
            if braas_hpc is None:
                self.report({'ERROR'}, "BRAAS HPC addon not found. Please install and enable it.")
                return {'CANCELLED'}

            try:
                braas_pref = braas_hpc.raas_pref.preferences()
                preset = braas_pref.cluster_presets[scene.raas_cluster_presets_index]
                ssh_server_name = braas_hpc.raas_config.GetServerFromType(preset.cluster_name.upper())
            except (AttributeError, IndexError, KeyError) as e:
                self.report({'ERROR'}, f"BRAAS HPC addon is not enabled or no cluster preset is selected ({e}).")
                return {'CANCELLED'}

            scene.haystack_remote_list.clear()
            scene.haystack_remote_list_index = -1

            scene.haystack_remote_path = join_remote_path(scene.haystack_remote_path, self.name, is_directory=True)

            item = scene.haystack_remote_list.add()
            item.Name = ".."
            item.is_directory = True

            # The path is quoted, so names with spaces or shell characters are safe.
            remote_path = shell_quote_path(scene.haystack_remote_path)

            # 'ls -p' appends '/' to directories: list folders first, then files.
            for is_dir, grep_filter in ((True, "grep -e /"), (False, "grep -v /")):
                try:
                    remote_file_list = braas_hpc.raas_connection.ssh_command_sync(ssh_server_name, f"ls -p {remote_path} | {grep_filter}", preset)
                    lines = remote_file_list.split('\n')

                    for line in lines:
                        if len(line) > 0:
                            item = scene.haystack_remote_list.add()
                            item.Name = line
                            item.is_directory = is_dir
                except Exception as e:
                    print(f"HayStack: listing of remote path {scene.haystack_remote_path} failed: {e}")

            node = getattr(context, 'active_node', None)
            if isinstance(node, HayStackBaseNode) and pref.haystack_remote and hasattr(node, 'dir_path_remote'):
                node.dir_path_remote = str(scene.haystack_remote_path)

        else:
            node = getattr(context, 'active_node', None)
            if isinstance(node, HayStackBaseNode) and pref.haystack_remote and hasattr(node, 'file_path_remote'):
                node.file_path_remote = join_remote_path(scene.haystack_remote_path, self.name, is_directory=False)

        return {"FINISHED"}

class HAYSTACK_PG_remote_files(PropertyGroup):
    """One entry (file or directory) of the remote file listing."""
    Name : StringProperty(
        name="Name"
        ) # type: ignore

    is_directory : BoolProperty(
        default=False
        ) # type: ignore

class HAYSTACK_UL_remote_files(UIList):
    """Remote file listing; clicking an entry opens the directory or selects the file."""
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        #row = layout.row()
        #row.label(text=item.Name)
        op = layout.operator(HAYSTACK_OT_update_remote_files.bl_idname, text=item.Name, icon='FILE_FOLDER' if item.is_directory else 'FILE_BLEND')
        op.name = item.Name
        op.is_directory = item.is_directory

class HAYSTACK_PT_remote_file_path_node(Panel):
    """Remote file browser (sidebar 'Node' tab), shown when remote paths are enabled"""
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "Node"
    bl_label = "Remote"   

    @classmethod
    def poll(cls, context):
        pref = haystack_pref.preferences()        
        return context.active_node is not None and isinstance(context.active_node, HayStackBaseNode) and pref.haystack_remote

    def draw(self, context):
        layout = self.layout
        #node = context.active_node    

        col = layout.column()
        col.prop(context.scene, "haystack_remote_path")
        col.operator(HAYSTACK_OT_update_remote_files.bl_idname)
        col.template_list("HAYSTACK_UL_remote_files", "", context.scene, "haystack_remote_list", context.scene, "haystack_remote_list_index")


class HAYSTACK_PT_ComposerPanel(Panel):
    """HAYSTACK Composer panel in Node Editor"""
    bl_label = "HAYSTACK Composer"
    bl_idname = "HAYSTACK_PT_composer_panel"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "HAYSTACK"
    
    @classmethod
    def poll(cls, context):
        space = context.space_data
        return space is not None and space.type == 'NODE_EDITOR' and space.tree_type == HAYSTACK_TREE_TYPE

    def draw(self, context):
        layout = self.layout
        tree = context.space_data.edit_tree
        
        # hayStack version the command line is generated for
        if tree:
            layout.prop(tree, "haystack_version", text="hayStack")
            if tree.haystack_version == HAYSTACK_VERSION_NEWER:
                col = layout.column(align=True)
                col.label(text="Newer hsBlender: old protocol,", icon='ERROR')
                col.label(text="not for BRaaS-HPC interactive")

        # Code generation buttons
        layout.operator(HAYSTACK_OT_GenerateCodeTree.bl_idname, icon='FILE_SCRIPT')

        box = layout.box()
        
        active_node = tree.nodes.active if tree else None

        if active_node:
            box.label(text=f"Active Node: {active_node.name}")
        else:
            box.label(text="No Active Node")

        col = box.column()
        # Auto-generate checkbox
        if tree:
            #box.separator()            
            col.prop(tree, "auto_generate_code_fps", text="Auto Generate Node Code FPS")
            col.prop(tree, "auto_generate_code", text="Auto Generate Node Code")

        col.separator()
        col.operator(HAYSTACK_OT_GenerateCodeNode.bl_idname, icon='NODE')        

##################################################LOADING###################################################################    
# UMesh
class HayStackLoadUMeshNode(HayStackBaseNode):
    bl_idname = 'HayStackLoadUMeshNodeType'
    bl_label = 'UMesh'
    bl_description = 'a umesh file of unstructured mesh data'
    hs_content = True

    file_path: StringProperty(
        name="File",
        default="",
        subtype="FILE_PATH",        
        #update = update_property
    ) # type: ignore

    file_path_remote: StringProperty(
        name="File",
        default="",
        #update = update_property
    ) # type: ignore          
    
    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')        
    
    def generate_code(self):
        command = []
        # hayStack recognizes the file by its '.umesh' extension (case-sensitive)
        command.append(check_extension(self.get_file_path(), ".umesh"))
        return command

    def draw_buttons(self, context, layout):
         self.draw_file_path(layout)

# OBJ
class HayStackLoadOBJNode(HayStackBaseNode):
    bl_idname = 'HayStackLoadOBJNodeType'
    bl_label = 'OBJ'
    bl_description = 'a OBJ file of mesh data'
    hs_content = True

    file_path: StringProperty(
        name="File",
        subtype="FILE_PATH",        
        default="",
        #update = update_property
    ) # type: ignore

    file_path_remote: StringProperty(
        name="File",
        default="",
        #update = update_property
    ) # type: ignore          
    
    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')        
    
    def generate_code(self):
        command = []
        # hayStack recognizes the file by its '.obj' extension (case-sensitive)
        command.append(check_extension(self.get_file_path(), ".obj"))
        return command

    def draw_buttons(self, context, layout):
         self.draw_file_path(layout)


# Mini
class HayStackLoadMiniNode(HayStackBaseNode):
    bl_idname = 'HayStackLoadMiniNodeType'
    bl_label = 'Mini'
    bl_description = 'a mini file of mesh data'
    hs_content = True

    file_path: StringProperty(
        name="File",
        default="",
        subtype="FILE_PATH",        
        #update = update_property
    ) # type: ignore

    file_path_remote: StringProperty(
        name="File",
        default="",
        #update = update_property
    ) # type: ignore      
    
    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')        
    
    def generate_code(self):
        command = []
        # hayStack recognizes the file by its '.mini' extension (case-sensitive)
        command.append(check_extension(self.get_file_path(), ".mini"))
        return command

    def draw_buttons(self, context, layout):
         self.draw_file_path(layout)


#spheres://1@/path/to/particles.p4:format=xyzi:radius=1
# Spheres
class HayStackLoadSpheresNode(HayStackBaseNode):
    bl_idname = 'HayStackLoadSpheresNodeType'
    bl_label = 'Spheres'
    bl_description = 'a file of raw spheres'
    hs_content = True

    num_parts: IntProperty(
        name="Parts",
        description="Number of parts the spheres are split into (distributed over the data groups)",
        default=1,
        min=1,
        #update = update_property
    ) # type: ignore

    file_path: StringProperty(
        name="File",
        default="",
        subtype="FILE_PATH",        
        #update = update_property
    ) # type: ignore

    file_path_remote: StringProperty(
        name="File",
        default="",
        #update = update_property
    ) # type: ignore    

    # Identifier -> value of the 'format' key (case matters: 'XYZ' is double, 'xyz' float)
    format_values = {
        'XYZ': "xyz",
        'XYZ_DOUBLE': "XYZ",
        'XYZF': "xyzf",
        'XYZI': "xyzi",
        'PCR': "pcr",
        'DLAF': "dlaf",
    }

    format_items = [
        ('XYZ', "xyz", "Position only: 3 floats per sphere"),
        ('XYZ_DOUBLE', "XYZ", "Position only: 3 doubles per sphere"),
        ('XYZF', "xyzf", "Position and scalar: 4 floats per sphere (colored by 'Map' range)"),
        ('XYZI', "xyzi", "Position and type: 3 floats and an uint32 per sphere (colored by type)"),
        ('PCR', "pcr", "Position, color, radius: 7 floats per sphere"),
        ('DLAF', "dlaf", "DLAF file (with header, radius and distances)"),
    ]

    format: EnumProperty(
        name="Format",
        description="Choose the format",
        items=format_items,
        default='XYZ',
        #update = update_property
    ) # type: ignore

    radiusEnable: BoolProperty(
        name="Radius",
        description="Set the radius; otherwise --default-radius (Properties node) is used",
        default=True,
    ) # type: ignore

    radius: FloatProperty(
        name="Radius",
        default=1,
        #update = update_property
    ) # type: ignore

    begin: IntProperty(
        name="Begin",
        description="Index of the first sphere to load",
        default=0,
        min=0,
    ) # type: ignore

    count: IntProperty(
        name="Count",
        description="Number of spheres to load (0 = all)",
        default=0,
        min=0,
    ) # type: ignore

    end: IntProperty(
        name="End",
        description="Index after the last sphere to load (0 = not set)",
        default=0,
        min=0,
    ) # type: ignore

    skipBytes: IntProperty(
        name="Skip Bytes",
        description="Size of a file header to skip (not for dlaf)",
        default=0,
        min=0,
    ) # type: ignore

    skip: IntProperty(
        name="Skip",
        description="dlaf only: load only every n-th sphere (0 = all)",
        default=0,
        min=0,
    ) # type: ignore

    mapEnable: BoolProperty(
        name="Map",
        description="xyzf only: color the spheres by mapping the scalar range to colors",
        default=False,
    ) # type: ignore

    map_range: FloatVectorProperty(
        name="Map",
        description="xyzf only: scalar range (lower, upper) mapped to colors",
        size=2,
        default=(0.0, 1.0),
    ) # type: ignore

    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')

    def generate_code(self):
        command = []
        # A HayStack resource specifier must be a single argument:
        # type://[N@]path[:key=value]*
        keys = [("format", self.format_values[self.format])]
        if self.radiusEnable:
            keys.append(("radius", format_float(self.radius)))
        if self.begin > 0:
            keys.append(("begin", self.begin))
        if self.count > 0:
            keys.append(("count", self.count))
        if self.end > 0:
            keys.append(("end", self.end))
        if self.skipBytes > 0 and self.format != 'DLAF':
            keys.append(("skipBytes", self.skipBytes))
        if self.skip > 0 and self.format == 'DLAF':
            keys.append(("skip", self.skip))
        if self.mapEnable and self.format == 'XYZF':
            keys.append(("map", format_floats(self.map_range)))
        command.append(haystack_url("spheres", self.get_file_path(), self.num_parts, keys))
        return command

    def draw_buttons(self, context, layout):
        # layout.use_property_split = True
        # layout.use_property_decorate = False  # No animation.

        self.draw_file_path(layout)

        row = layout.column(align=True)
        row.prop(self, "num_parts")
        row.prop(self, "format")
        row.prop(self, "radiusEnable")
        if self.radiusEnable:
            row.prop(self, "radius")
        row.prop(self, "begin")
        row.prop(self, "count")
        row.prop(self, "end")
        if self.format == 'DLAF':
            row.prop(self, "skip")
        else:
            row.prop(self, "skipBytes")
        if self.format == 'XYZF':
            row.prop(self, "mapEnable")
            if self.mapEnable:
                row.prop(self, "map_range")


# TSTri
class HayStackLoadTSTriNode(HayStackBaseNode):
    bl_idname = 'HayStackLoadTSTriNodeType'
    bl_label = 'TSTri'
    bl_description = 'Tim Sandstrom type .tri files'
    hs_content = True

    num_parts: IntProperty(
        name="Parts",
        description="Number of parts the triangles are split into (distributed over the data groups)",
        default=1,
        min=1,
    ) # type: ignore

    count: IntProperty(
        name="Count",
        description="Number of triangles to load (0 = all)",
        default=0,
        min=0,
    ) # type: ignore

    file_path: StringProperty(
        name="File",
        default="",
        subtype="FILE_PATH",        
        #update = update_property
    ) # type: ignore

    file_path_remote: StringProperty(
        name="File",
        default="",
        #update = update_property
    ) # type: ignore          
    
    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')        
    
    def generate_code(self):
        command = []
        keys = []
        if self.count > 0:
            keys.append(("count", self.count))
        command.append(haystack_url("ts.tri", self.get_file_path(), self.num_parts, keys))
        return command

    def draw_buttons(self, context, layout):
        self.draw_file_path(layout)

        row = layout.column(align=True)
        row.prop(self, "num_parts")
        row.prop(self, "count")

# NanoVDB
class HayStackLoadNanoVDBNode(HayStackBaseNode):
    bl_idname = 'HayStackLoadNanoVDBNodeType'
    bl_label = 'NanoVDB'
    bl_description = ('NanoVDB files (float grids). '
                      'The first grid of the file is loaded whole, as one part, and placed by its own transform')
    hs_content = True

    # Kept for files saved with older versions of the add-on. hayStack loads a
    # NanoVDB grid whole, as one part: nvdb://1@<file> is always generated.
    num_parts: IntProperty(
        name="Parts",
        description="Ignored: hayStack loads a NanoVDB grid as one part (nvdb://1@...)",
        default=1,
        min=1,
    ) # type: ignore

    extractEnable: BoolProperty(
        name="Extract",
        description="Ignored: hayStack loads the whole NanoVDB grid (the 'extract' key is not generated)",
        default=False,
    ) # type: ignore

    extract: IntVectorProperty(
        name="Extract",
        description="Ignored: hayStack loads the whole NanoVDB grid",
        size=6,
        default=(0, 0, 0, 64, 64, 64),
    ) # type: ignore

    file_path: StringProperty(
        name="File",
        default="",
        subtype="FILE_PATH",        
        #update = update_property
    ) # type: ignore

    file_path_remote: StringProperty(
        name="File",
        default="",
        #update = update_property
    ) # type: ignore

    spacing: FloatVectorProperty(
        name="Spacing",
        description="Ignored: the grid's own voxel size is used",
        size=3,
        subtype='XYZ_LENGTH',
        default=(1, 1, 1),
        #update = update_property
    ) # type: ignore

    spacingEnable: BoolProperty(
        name="Spacing",
        description="Ignored: the grid's own voxel size is used (the 'spacing' key is not generated)",
        default=False,
        #update = update_property
    ) # type: ignore                
    
    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')        
    
    def generate_code(self):
        # hayStack loads the (first) grid whole, as one part, placed by the grid's
        # own transform: Parts, Spacing and Extract are not generated (hayStack
        # would only print that it ignores them)
        return [haystack_url("nvdb", self.get_file_path(), 1)]

    def draw_buttons(self, context, layout):
        self.draw_file_path(layout)

        col = layout.column(align=True)
        col.label(text="Loaded whole, as one part", icon='INFO')
        col.label(text="(Parts/Spacing/Extract ignored)")

#raw://4@/path/to/magnetic-512-volume.raw:format=float:dims=512,512,512
# RAWVolume
class HayStackLoadRAWVolumeNode(HayStackBaseNode):
    bl_idname = 'HayStackLoadRAWVolumeNodeType'
    bl_label = 'RAWVolume'
    bl_description = 'a file of raw volume'
    hs_content = True

    num_parts: IntProperty(
        name="Parts",
        description="Number of bricks the volume is split into (distributed over the data groups)",
        default=1,
        min=1,
        #update = update_property
    ) # type: ignore

    file_path: StringProperty(
        name="File",
        default="",
        subtype="FILE_PATH",
        #update = update_property
    ) # type: ignore

    file_path_remote: StringProperty(
        name="File",
        default="",
        #update = update_property
    ) # type: ignore

    # hayStack supports uint8, uint16 and float voxels (double/float64 is not supported by its volumes)
    format_items = [
        ('UINT8', "uint8", "Format uint8"),
        ('BYTE', "byte", "Format byte"),
        ('FLOAT', "float", "Format float"),
        ('F', "f", "Format float"),
        ('UINT16', "uint16", "Format uint16"),
        ('AUTO', "auto", "No format: hayStack guesses it from the file name (contains 'uint8', 'uint16' or 'float')"),
    ]

    format: EnumProperty(
        name="Format",
        description="Choose the format",
        items=format_items,
        default='FLOAT',
        #update = update_property
    ) # type: ignore

    dimsEnable: BoolProperty(
        name="Dims",
        description="Set the dimensions; otherwise hayStack reads them from '_<x>x<y>x<z>_' in the file name",
        default=True,
    ) # type: ignore

    dims: IntVectorProperty(
        name="Dims",
        size=3,
        subtype='XYZ_LENGTH',
        default=(1, 1, 1),
        min=1,
        #update = update_property
    ) # type: ignore

    channels: IntProperty(
        name="Channels",
        description="1, or 4 (the color is read from uint8 files <file>.r, <file>.g and <file>.b)",
        default=1,
        min=1,
        max=4,
        #update = update_property
    ) # type: ignore

    extractEnable: BoolProperty(
        name="Extract",
        default=False,
        #update = update_property
    ) # type: ignore

    extract: IntVectorProperty(
        name="Extract",
        description="Sub-volume to load: lower corner x, y, z and size x, y, z (size 0 = up to the end of the volume)",
        size=6,
        default=(0, 0, 0, 0, 0, 0),
        min=0,
        #update = update_property
    ) # type: ignore

    isoValueEnable: BoolProperty(
        name="IsoValue",
        description="Extract an iso-surface instead of rendering the volume",
        default=False,
        #update = update_property
    ) # type: ignore

    isoValue: FloatProperty(
        name="IsoValue",
        default=1,
        #update = update_property
    ) # type: ignore



    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')
        self.width = 200 # Optionally adjust the default width of the node

    def generate_code(self):
        command = []
        keys = []
        if self.format != 'AUTO':
            keys.append(("format", self.format.lower()))
        if self.dimsEnable:
            keys.append(("dims", "%d,%d,%d" % tuple(self.dims)))

        # hayStack reads 1 channel, or 4 (scalar file and uint8 .r/.g/.b files)
        if self.channels not in (1, 4):
            raise ValueError("channels must be 1 or 4")
        keys.append(("channels", self.channels))

        if self.extractEnable:
            lower = list(self.extract[:3])
            size = list(self.extract[3:])
            for i in range(3):
                if size[i] <= 0:
                    # size 0: up to the end of the volume (a zero size would be an empty volume)
                    if not self.dimsEnable:
                        raise ValueError("extract with size 0 needs the dims")
                    size[i] = self.dims[i] - lower[i]
                if size[i] <= 0:
                    raise ValueError("the extracted sub-volume lies outside of the volume")
            # HayStack expects lower corner and size: lx,ly,lz,sx,sy,sz
            keys.append(("extract", ",".join(str(v) for v in lower + size)))

        if self.isoValueEnable:
            # hayStack reads 'iso' or 'isoValue'
            keys.append(("isoValue", format_float(self.isoValue)))

        command.append(haystack_url("raw", self.get_file_path(), self.num_parts, keys))
        return command

    def draw_buttons(self, context, layout):
        # layout.use_property_split = True
        # layout.use_property_decorate = False  # No animation.

        self.draw_file_path(layout)

        row = layout.column(align=True)
        row.prop(self, "num_parts")
        row.prop(self, "format")
        row.prop(self, "dimsEnable")
        if self.dimsEnable:
            row.prop(self, "dims")
        row.prop(self, "channels")

        row.prop(self, "extractEnable")
        if self.extractEnable:
            row.prop(self, "extract")

        row.prop(self, "isoValueEnable")
        if self.isoValueEnable:
            row.prop(self, "isoValue")

# Boxes
class HayStackLoadBoxesNode(HayStackBaseNode):
    bl_idname = 'HayStackLoadBoxesNodeType'
    bl_label = 'Boxes'
    bl_description = 'a file of raw boxes'
    hs_content = True

    num_parts: IntProperty(
        name="Parts",
        description="Number of parts the boxes are split into (distributed over the data groups)",
        default=1,
        min=1,
    ) # type: ignore

    begin: IntProperty(
        name="Begin",
        description="Index of the first box to load",
        default=0,
        min=0,
    ) # type: ignore

    file_path: StringProperty(
        name="File",
        default="",
        subtype="FILE_PATH",
        #update = update_property
    ) # type: ignore

    file_path_remote: StringProperty(
        name="File",
        default="",
        #update = update_property
    ) # type: ignore

    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')

    def generate_code(self):
        command = []
        keys = []
        if self.begin > 0:
            keys.append(("begin", self.begin))
        command.append(haystack_url("boxes", self.get_file_path(), self.num_parts, keys))
        return command

    def draw_buttons(self, context, layout):
        self.draw_file_path(layout)

        row = layout.column(align=True)
        row.prop(self, "num_parts")
        row.prop(self, "begin")

# Cylinders
class HayStackLoadCylindersNode(HayStackBaseNode):
    bl_idname = 'HayStackLoadCylindersNodeType'
    bl_label = 'Cylinders'
    bl_description = 'a file of cylinders (.swc neuron file, .raw transforms) or the built-in sample'
    hs_content = True

    num_parts: IntProperty(
        name="Parts",
        description="Number of parts (note: hayStack loads the whole file in every part)",
        default=1,
        min=1,
    ) # type: ignore

    use_sample: BoolProperty(
        name="Sample",
        description="Load hayStack's built-in sample cylinders instead of a file",
        default=False,
    ) # type: ignore

    scale: FloatVectorProperty(
        name="Scale",
        description="Scale of the vertices (.swc files only)",
        size=3,
        subtype='XYZ',
        default=(1.0, 1.0, 1.0),
    ) # type: ignore

    translate: FloatVectorProperty(
        name="Translate",
        description="Translation of the vertices (.swc files only); always written, hayStack's default is (1, 1, 1)",
        size=3,
        subtype='XYZ',
        default=(0.0, 0.0, 0.0),
    ) # type: ignore

    file_path: StringProperty(
        name="File",
        default="",
        subtype="FILE_PATH",
        #update = update_property
    ) # type: ignore

    file_path_remote: StringProperty(
        name="File",
        default="",
        #update = update_property
    ) # type: ignore

    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')

    def generate_code(self):
        command = []
        path = "sample" if self.use_sample else self.get_file_path()
        keys = []
        if tuple(self.scale) != (1.0, 1.0, 1.0):
            keys.append(("scale", format_floats(self.scale)))
        # always explicit: hayStack translates by (1,1,1) when the key is missing
        keys.append(("translate", format_floats(self.translate)))
        command.append(haystack_url("cylinders", path, self.num_parts, keys))
        return command

    def draw_buttons(self, context, layout):
        row = layout.column(align=True)
        row.prop(self, "use_sample")
        if not self.use_sample:
            self.draw_file_path(layout)

        row = layout.column(align=True)
        row.prop(self, "num_parts")
        row.prop(self, "scale")
        row.prop(self, "translate")

# SpatiallyPartitionedUMesh
class HayStackLoadSpatiallyPartitionedUMeshNode(HayStackBaseNode):
    bl_idname = 'HayStackLoadSpatiallyPartitionedUMeshNodeType'
    bl_label = 'SpatiallyPartitionedUMesh'
    bl_description = 'spatially partitioned umeshes (<prefix>.domains and <prefix>_NNNNN.umesh)'
    hs_content = True

    file_path: StringProperty(
        name="File",
        description="File prefix: <prefix>.domains and <prefix>_00000.umesh, ... are loaded",
        default="",
        subtype="FILE_PATH",
        #update = update_property
    ) # type: ignore

    file_path_remote: StringProperty(
        name="File",
        description="File prefix: <prefix>.domains and <prefix>_00000.umesh, ... are loaded",
        default="",
        #update = update_property
    ) # type: ignore

    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')

    def generate_code(self):
        command = []
        command.append(haystack_url("spumesh", self.get_file_path()))
        return command

    def draw_buttons(self, context, layout):
        self.draw_file_path(layout)

class HayStackLoadFileBaseNode(HayStackBaseNode):
    """Base of the data nodes loading one file (local and remote path, one output)."""
    bl_idname = 'HayStackLoadFileBaseNodeType'
    bl_label = 'LoadFileBase'
    bl_description = 'HayStack file loader'
    hs_content = True

    file_path: StringProperty(
        name="File",
        default="",
        subtype="FILE_PATH",
    ) # type: ignore

    file_path_remote: StringProperty(
        name="File",
        default="",
    ) # type: ignore

    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')

    def draw_buttons(self, context, layout):
        self.draw_file_path(layout)

# Capsules
class HayStackLoadCapsulesNode(HayStackLoadFileBaseNode):
    bl_idname = 'HayStackLoadCapsulesNodeType'
    bl_label = 'Capsules'
    bl_description = 'a file of raw capsules (.caps: two vertices of position, radius and color each)'

    num_parts: IntProperty(
        name="Parts",
        description="Number of parts the capsules are split into (distributed over the data groups)",
        default=1,
        min=1,
    ) # type: ignore

    begin: IntProperty(
        name="Begin",
        description="Index of the first capsule to load",
        default=0,
        min=0,
    ) # type: ignore

    count: IntProperty(
        name="Count",
        description="Number of capsules to load (0 = all)",
        default=0,
        min=0,
    ) # type: ignore

    def generate_code(self):
        keys = []
        if self.begin > 0:
            keys.append(("begin", self.begin))
            # hayStack computes the end of a part as 'end' + offset (not 'begin' + offset),
            # so 'end' must equal 'begin' to load the range [begin, begin+count)
            keys.append(("end", self.begin))
        if self.count > 0:
            keys.append(("count", self.count))
        return [haystack_url("capsules", self.get_file_path(), self.num_parts, keys)]

    def draw_buttons(self, context, layout):
        self.draw_file_path(layout)

        row = layout.column(align=True)
        row.prop(self, "num_parts")
        row.prop(self, "begin")
        row.prop(self, "count")

# TAMR
class HayStackLoadTAMRNode(HayStackLoadFileBaseNode):
    bl_idname = 'HayStackLoadTAMRNodeType'
    bl_label = 'TAMR'
    bl_description = 'a TAMR (AMR volume) file; hayStack cannot split it into parts'

    def generate_code(self):
        # TAMR files cannot be split: no N@
        return [haystack_url("tamr", self.get_file_path())]

# IsoDump
class HayStackLoadIsoDumpNode(HayStackLoadFileBaseNode):
    bl_idname = 'HayStackLoadIsoDumpNodeType'
    bl_label = 'IsoDump'
    bl_description = ('iso-surface dump: part i is read from <prefix><i>.vertex_coords.f3, '
                      '<prefix><i>.vertex_scalars.f1 and <prefix><i>.triangle_indices.i3')

    file_path: StringProperty(
        name="Prefix",
        description="File prefix: <prefix>0.vertex_coords.f3, <prefix>0.vertex_scalars.f1, ... are loaded",
        default="",
        subtype="FILE_PATH",
    ) # type: ignore

    file_path_remote: StringProperty(
        name="Prefix",
        description="File prefix: <prefix>0.vertex_coords.f3, <prefix>0.vertex_scalars.f1, ... are loaded",
        default="",
    ) # type: ignore

    num_parts: IntProperty(
        name="Parts",
        description="Number of dumped parts (files <prefix>0.* to <prefix><N-1>.*)",
        default=1,
        min=1,
    ) # type: ignore

    mapFromEnable: BoolProperty(
        name="Map From",
        description="Scalar range mapped to colors (hayStack default 0, 1)",
        default=False,
    ) # type: ignore

    map_from: FloatVectorProperty(
        name="Map From",
        description="Scalar range (lower, upper) mapped to colors",
        size=2,
        default=(0.0, 1.0),
    ) # type: ignore

    def generate_code(self):
        keys = []
        if self.mapFromEnable:
            keys.append(("map_from", format_floats(self.map_from)))
        return [haystack_url("iso-dump", self.get_file_path(), self.num_parts, keys)]

    def draw_buttons(self, context, layout):
        self.draw_file_path(layout)

        row = layout.column(align=True)
        row.prop(self, "num_parts")
        row.prop(self, "mapFromEnable")
        if self.mapFromEnable:
            row.prop(self, "map_from")

# RGBTris
class HayStackLoadRGBTrisNode(HayStackLoadFileBaseNode):
    bl_idname = 'HayStackLoadRGBTrisNodeType'
    bl_label = 'RGBTris'
    bl_description = 'a file of raw triangles with per-vertex colors (.rgbtris)'

    num_parts: IntProperty(
        name="Parts",
        description="Number of parts the triangles are split into (distributed over the data groups)",
        default=1,
        min=1,
    ) # type: ignore

    def generate_code(self):
        return [haystack_url("rgbtris", self.get_file_path(), self.num_parts)]

    def draw_buttons(self, context, layout):
        self.draw_file_path(layout)
        layout.prop(self, "num_parts")

# VMD / hayStack binary files (loaded by their extension only)
class HayStackLoadBinaryNode(HayStackLoadFileBaseNode):
    bl_idname = 'HayStackLoadBinaryNodeType'
    bl_label = 'VMD/HSMesh'
    bl_description = 'VMD spheres/cylinders/mesh or hayStack mesh files (recognized by their extension)'

    # type: (extension, can be split into parts)
    format_info = {
        'VMDSPHERES': (".vmdspheres", True),
        'VMDCYLS': (".vmdcyls", False),
        'VMDMESH': (".vmdmesh", False),
        'HSMESH': (".hsmesh", False),
    }

    format_items = [
        ('VMDSPHERES', "vmdspheres", "VMD spheres (.vmdspheres)"),
        ('VMDCYLS', "vmdcyls", "VMD cylinders (.vmdcyls), cannot be split into parts"),
        ('VMDMESH', "vmdmesh", "VMD triangle mesh (.vmdmesh), cannot be split into parts"),
        ('HSMESH', "hsmesh", "hayStack triangle mesh (.hsmesh), cannot be split into parts"),
    ]

    format: EnumProperty(
        name="Format",
        items=format_items,
        default='VMDSPHERES',
    ) # type: ignore

    num_parts: IntProperty(
        name="Parts",
        description="Number of parts (only vmdspheres can be split)",
        default=1,
        min=1,
    ) # type: ignore

    def generate_code(self):
        ext, splittable = self.format_info[self.format]
        # hayStack recognizes these files only by their extension: no keys can be added
        path = check_extension(self.get_file_path(), ext)
        if self.num_parts > 1 and not splittable:
            raise ValueError(f"{ext} files cannot be split into parts")
        parts = self.num_parts if self.num_parts > 1 else None
        return [haystack_url(self.format.lower(), path, parts)]

    def draw_buttons(self, context, layout):
        self.draw_file_path(layout)

        row = layout.column(align=True)
        row.prop(self, "format")
        row.prop(self, "num_parts")

# MaterialsTest
class HayStackLoadMaterialsTestNode(HayStackBaseNode):
    bl_idname = 'HayStackLoadMaterialsTestNodeType'
    bl_label = 'MaterialsTest'
    bl_description = 'built-in test scene: 10x10 spheres of varying roughness and metallic'
    hs_content = True

    num_parts: IntProperty(
        name="Parts",
        description="Number of parts the spheres are distributed into",
        default=1,
        min=1,
        max=100,
    ) # type: ignore

    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')

    def generate_code(self):
        if self.num_parts > 1:
            return ["materialsTest://%d@" % self.num_parts]
        return ["materialsTest://"]

    def draw_buttons(self, context, layout):
        layout.prop(self, "num_parts")

# Gadget
class HayStackLoadGadgetNode(HayStackLoadFileBaseNode):
    bl_idname = 'HayStackLoadGadgetNodeType'
    bl_label = 'Gadget'
    bl_description = ('Gadget snapshot as spheres or a NanoVDB density grid '
                      '(only in the newer hayStack mj/blender_cycles built with the Gadget I/O library)')

    format_items = [
        ('spheres', "spheres", "Particles as spheres"),
        ('nanovdb', "nanovdb", "Particles splatted into a NanoVDB density grid"),
    ]

    format: EnumProperty(
        name="Format",
        items=format_items,
        default='spheres',
    ) # type: ignore

    radiusEnable: BoolProperty(
        name="Radius",
        description="Set the sphere radius; otherwise --default-radius (Properties node) is used",
        default=False,
    ) # type: ignore

    radius: FloatProperty(
        name="Radius",
        default=0.1,
    ) # type: ignore

    grid: IntProperty(
        name="Grid",
        description="nanovdb: grid resolution",
        default=1,
        min=1,
    ) # type: ignore

    MaxMemSize: IntProperty(
        name="MaxMemSize",
        description="Gadget I/O: MaxMemSize",
        default=10000,
        min=1,
    ) # type: ignore

    BufferSize: IntProperty(
        name="BufferSize",
        description="Gadget I/O: BufferSize",
        default=100,
        min=1,
    ) # type: ignore

    PartAllocFactor: FloatProperty(
        name="PartAllocFactor",
        description="Gadget I/O: PartAllocFactor",
        default=1.2,
    ) # type: ignore

    ParticleType: IntProperty(
        name="ParticleType",
        description="Gadget particle type to load",
        default=0,
        min=0,
    ) # type: ignore

    def generate_code(self):
        # gadget:// is not known by the deployed hayStack (mj/blender)
        self.require_version(HAYSTACK_VERSION_NEWER, "gadget://")

        keys = [("format", self.format)]
        if self.radiusEnable:
            keys.append(("radius", format_float(self.radius)))
        if self.format == 'nanovdb':
            keys.append(("grid", self.grid))
        # only non-default Gadget I/O settings
        if self.MaxMemSize != 10000:
            keys.append(("MaxMemSize", self.MaxMemSize))
        if self.BufferSize != 100:
            keys.append(("BufferSize", self.BufferSize))
        if abs(self.PartAllocFactor - 1.2) > 1e-6:
            keys.append(("PartAllocFactor", format_float(self.PartAllocFactor)))
        if self.ParticleType != 0:
            keys.append(("ParticleType", self.ParticleType))
        # hayStack loads a Gadget snapshot as one part
        return [haystack_url("gadget", self.get_file_path(), None, keys)]

    def draw_buttons(self, context, layout):
        self.draw_file_path(layout)

        row = layout.column(align=True)
        row.prop(self, "format")
        if self.format == 'nanovdb':
            row.prop(self, "grid")
        row.prop(self, "radiusEnable")
        if self.radiusEnable:
            row.prop(self, "radius")
        row.prop(self, "ParticleType")
        row.prop(self, "MaxMemSize")
        row.prop(self, "BufferSize")
        row.prop(self, "PartAllocFactor")

##################################################Scene###################################################################
def camera_poll(self, object):
    return object.type == 'CAMERA'

def sun_poll(self, object):
    return object.type == 'LIGHT' and object.data.type == 'SUN'

def camera_vertical_fov(camera, scene):
    """Vertical field of view (radians) of a perspective Blender camera for the scene's render size."""
    render = scene.render
    width = render.resolution_x * render.pixel_aspect_x
    height = render.resolution_y * render.pixel_aspect_y
    fit = camera.sensor_fit
    if fit == 'VERTICAL':
        return 2.0 * math.atan(camera.sensor_height / (2.0 * camera.lens))
    angle = 2.0 * math.atan(camera.sensor_width / (2.0 * camera.lens))
    if fit == 'AUTO' and height > width:
        # AUTO fits the sensor width to the larger side
        return angle
    return 2.0 * math.atan(math.tan(angle / 2.0) * height / width)

#--camera 33.7268 519.912 545.901 499.61 166.807 -72.1014 0 1 0 -fovy 60
#   fromCL.camera.vp.x = std::stof(av[++i]);
#   fromCL.camera.vp.y = std::stof(av[++i]);
#   fromCL.camera.vp.z = std::stof(av[++i]);
#   fromCL.camera.vi.x = std::stof(av[++i]);
#   fromCL.camera.vi.y = std::stof(av[++i]);
#   fromCL.camera.vi.z = std::stof(av[++i]);
#   fromCL.camera.vu.x = std::stof(av[++i]);
#   fromCL.camera.vu.y = std::stof(av[++i]);
#   fromCL.camera.vu.z = std::stof(av[++i]);

#   fromCL.camera.fovy = std::stof(av[++i]);
# (--camera-pdu pos dir up is the same camera given by a direction, so it is not offered)
# Camera
class HayStackCameraNode(HayStackBaseNode):
    bl_idname = 'HayStackCameraNodeType'
    bl_label = 'Camera'
    bl_description = 'Camera (--camera, -fovy; hsViewer/hsOffline only, hsBlender uses the Blender view)'

    # Define the PointerProperty for selecting camera objects
    camera_object: PointerProperty(
        name="Camera",
        description="Take position, target (focus distance or 1 ahead), up vector and vertical "
                    "field of view from this perspective camera instead of the values below",
        type=Object,
        poll=camera_poll,
        #update = update_property
    ) # type: ignore

    vp: FloatVectorProperty(
        name="vp",
        description="Position (from)",
        size=3,
        subtype='XYZ',
        default=(0.0, 0.0, 0.0),
        #update = update_property
    ) # type: ignore

    vi: FloatVectorProperty(
        name="vi",
        description="Point of interest (at)",
        size=3,
        subtype='XYZ',
        default=(0.0, 0.0, 0.0),
        #update = update_property
    ) # type: ignore

    vu: FloatVectorProperty(
        name="vu",
        description="Up vector",
        size=3,
        subtype='XYZ',
        default=(0.0, 1.0, 0.0),
        #update = update_property
    ) # type: ignore

    fovy: FloatProperty(
        name="fovy",
        description="Vertical field of view in degrees",
        default=60.0,
        #update = update_property
    ) # type: ignore

    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')
        self.width = 200 # Optionally adjust the default width of the node

    def draw_buttons(self, context, layout):
        col = layout.column()
        col.prop(self, "camera_object")

        box = layout.box()
        col = box.column()
        # the values are taken from the camera object when one is set
        col.enabled = self.camera_object is None
        col.prop(self, "vp", text="vp")
        col.prop(self, "vi", text="vi")
        col.prop(self, "vu", text="vu")
        col = layout.column()
        col.enabled = self.camera_object is None
        col.prop(self, "fovy", text="fovy")
        layout.label(text="Ignored by hsBlender", icon='INFO')

    def get_camera(self):
        """Returns (vp, vi, vu, fovy in degrees) from the camera object or the node values."""
        obj = self.camera_object
        if obj is None:
            return tuple(self.vp), tuple(self.vi), tuple(self.vu), self.fovy

        camera = obj.data
        if camera.type != 'PERSP':
            raise ValueError(f"camera '{obj.name}' is not a perspective camera")
        rotation = obj.matrix_world.to_3x3()
        position = obj.matrix_world.translation
        # Blender cameras look along their local -Z axis, +Y is up
        forward = (rotation @ Vector((0.0, 0.0, -1.0))).normalized()
        up = (rotation @ Vector((0.0, 1.0, 0.0))).normalized()
        distance = camera.dof.focus_distance if camera.dof.focus_distance > 0.0 else 1.0
        target = position + forward * distance
        fovy = math.degrees(camera_vertical_fov(camera, bpy.context.scene))
        return tuple(position), tuple(target), tuple(up), fovy

    def generate_code(self):
        vp, vi, vu, fovy = self.get_camera()
        command = []
        command.append("--camera")
        command.extend(format_float(v) for v in vp)
        command.extend(format_float(v) for v in vi)
        command.extend(format_float(v) for v in vu)
        command.append("-fovy")
        command.append(str(round(fovy, 3)))
        return command


#TransferFunction
# hayStack .xf file (TransferFunction::load): size_t magic, float base density slider v
# (density = 1.1^(v-100)), absolute domain (2 floats), relative domain in percent
# (2 floats), int number of colors, RGBA float colors.
XF_FILE_FORMAT_MAGIC = 0x1235abc000
XF_NUM_COLORS = 128

def tf_material_values(material, num_colors=XF_NUM_COLORS):
    """Reads (colors, domain, base density) from a transfer function material.

    Uses the nodes made by 'Create Material' (as the BRaaS-HPC render engine does):
    RGB from the Color Ramp, opacity from the Float Curve (or the ramp alpha),
    the domain from the 'DomainX'/'DomainY' values and the 'Base Density' value.
    """
    if material is None or material.node_tree is None:
        raise ValueError("no transfer function material")
    nodes = material.node_tree.nodes
    color_ramp = next((n for n in nodes if n.bl_idname == 'ShaderNodeValToRGB'), None)
    float_curve = next((n for n in nodes if n.bl_idname == 'ShaderNodeFloatCurve'), None)
    if float_curve is not None:
        # a curve mapping must be initialized before it is evaluated
        float_curve.mapping.initialize()

    colors = []
    for i in range(num_colors):
        t = i / (num_colors - 1)
        rgba = [1.0, 1.0, 1.0, 1.0]
        if color_ramp is not None:
            rgba = list(color_ramp.color_ramp.evaluate(t))
        if float_curve is not None:
            rgba[3] = float_curve.mapping.evaluate(float_curve.mapping.curves[0], t)
        colors.append(rgba)

    def value(name, default):
        node = nodes.get(name)
        return float(node.outputs[0].default_value) if node is not None else default

    domain = (value("DomainX", 0.0), value("DomainY", 1.0))
    base_density = value("Base Density", 1.0)
    return colors, domain, base_density

def write_xf_file(filepath, colors, domain, base_density):
    """Writes a hayStack transfer function (.xf) file."""
    # the file stores the slider value v of the density 1.1^(v-100)
    slider = 100.0 + math.log(max(base_density, 1e-30)) / math.log(1.1)
    data = struct.pack('<Q', XF_FILE_FORMAT_MAGIC)
    data += struct.pack('<f', slider)
    # absolute domain, then the relative domain (0..100 %) inside it
    data += struct.pack('<4f', domain[0], domain[1], 0.0, 100.0)
    data += struct.pack('<i', len(colors))
    for rgba in colors:
        data += struct.pack('<4f', *rgba)
    with open(filepath, 'wb') as f:
        f.write(data)

class HAYSTACK_OT_tf_create_material(Operator):
    """Create a transfer function material (color ramp, opacity curve, domain and density values) for the node"""
    bl_idname = 'haystack_composer.tf_create_material'
    bl_label = 'Create Material'

    def execute(self, context):
        # The node is passed by the button drawn in HayStackTransferFunctionNode.draw_buttons().
        tf_node = getattr(context, 'node', None)
        if tf_node is None:
            self.report({'ERROR'}, "No TransferFunction node in context")
            return {'CANCELLED'}

        # Create a new material (since Blender 5.0 materials always use nodes;
        # Material.use_nodes is deprecated and only set when there is no node tree)
        material = bpy.data.materials.new(name="TFMaterial")
        if material.node_tree is None:
            material.use_nodes = True
        nodes = material.node_tree.nodes

        # Clear default nodes
        nodes.clear()

        # Create Color Ramp node
        color_ramp = nodes.new(type="ShaderNodeValToRGB")
        color_ramp.location = (0, 200)

        # Create Float Curve node
        float_curve = nodes.new(type="ShaderNodeFloatCurve")
        float_curve.location = (200, 200)

        # Create Value node for DomainX
        value_domain_x = nodes.new(type="ShaderNodeValue")
        value_domain_x.location = (-200, 0)
        value_domain_x.name = "DomainX"
        value_domain_x.label = "DomainX"
        value_domain_x.outputs[0].default_value = 0.0

        # Create Value node for DomainY
        value_domain_y = nodes.new(type="ShaderNodeValue")
        value_domain_y.location = (-200, -200)
        value_domain_y.name = "DomainY"
        value_domain_y.label = "DomainY"
        value_domain_y.outputs[0].default_value = 1.0

        # Create Value node for Base Density
        value_base_density = nodes.new(type="ShaderNodeValue")
        value_base_density.location = (-400, 0)
        value_base_density.name = "Base Density"
        value_base_density.label = "Base Density"
        value_base_density.outputs[0].default_value = 1.0

        tf_node.material = material
        # local file next to the .blend file ('Write XF File' / 'Generate Tree Code' write it)
        tf_node.file_path = "//" + material.name + ".xf"
        tf_node.file_path_remote = material.name + ".xf"

        return {"FINISHED"}

class HAYSTACK_OT_tf_write_xf(Operator):
    """Write the transfer function material of the node to its local .xf file
(with remote paths, upload the written file to the remote XF path)"""
    bl_idname = 'haystack_composer.tf_write_xf'
    bl_label = 'Write XF File'

    def execute(self, context):
        # The node is passed by the button drawn in HayStackTransferFunctionNode.draw_buttons().
        tf_node = getattr(context, 'node', None)
        if tf_node is None:
            self.report({'ERROR'}, "No TransferFunction node in context")
            return {'CANCELLED'}
        try:
            filepath = tf_node.write_xf()
        except (ValueError, OSError) as e:
            self.report({'ERROR'}, f"Writing the .xf file failed: {e}")
            return {'CANCELLED'}
        self.report({'INFO'}, f"Transfer function written to '{filepath}'")
        return {"FINISHED"}

class HayStackTransferFunctionNode(HayStackBaseNode):
    bl_idname = 'HayStackTransferFunctionNodeType'
    bl_label = 'TransferFunction'
    bl_description = 'TransferFunction (-xf file.xf); Write XF File writes the material to the local file'

    # Define the PointerProperty for selecting camera objects
    material: PointerProperty(
        name="Material",
        description="Transfer function material (see Create Material) written to the .xf file",
        type=Material,
        #update = update_property
    ) # type: ignore

    file_path: StringProperty(
        name="XF",
        default="",
        subtype="FILE_PATH",
        #update = update_property
    ) # type: ignore

    file_path_remote: StringProperty(
        name="File",
        description="Transfer function file on the cluster (upload the locally written .xf file there)",
        default="",
        #update = update_property
    ) # type: ignore

    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')
        self.width = 200

    def write_xf(self):
        """Writes the material to the local .xf file (file_path); returns its path."""
        filepath = bpy.path.abspath(self.file_path)
        if not self.file_path:
            raise ValueError("no local XF file set")
        colors, domain, base_density = tf_material_values(self.material)
        write_xf_file(filepath, colors, domain, base_density)
        return filepath

    def draw_buttons(self, context, layout):
        self.draw_file_path(layout)

        col = layout.column()
        col.prop(self, "material")
        col.operator("haystack_composer.tf_create_material")
        row = col.row()
        row.enabled = self.material is not None
        row.operator("haystack_composer.tf_write_xf")

    def generate_code(self):
        command = []
        # bpy.context.scene.haystack.server_settings.mat_volume = self.material
        command.append("-xf")
        path = self.get_file_path()
        if not path:
            raise ValueError("no XF file set")
        command.append(path)
        return command

# Environment map
class HayStackEnvMapNode(HayStackBaseNode):
    bl_idname = 'HayStackEnvMapNodeType'
    bl_label = 'Environment Map'
    bl_description = 'Environment map light (-env file.mini); ignored by hsBlender of the newer hayStack'

    file_path: StringProperty(
        name="File",
        description="miniScene (.mini) file with the environment map",
        default="",
        subtype="FILE_PATH",
    ) # type: ignore

    file_path_remote: StringProperty(
        name="File",
        description="miniScene (.mini) file with the environment map",
        default="",
    ) # type: ignore

    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')

    def generate_code(self):
        # the newer hsBlender parses -env, but does not pass it to the loader
        self.require_version(HAYSTACK_VERSION_DEPLOYED, "-env")
        return ["-env", check_extension(self.get_file_path(), ".mini")]

    def draw_buttons(self, context, layout):
        self.draw_file_path(layout)

# Directional light
class HayStackDirLightNode(HayStackBaseNode):
    bl_idname = 'HayStackDirLightNodeType'
    bl_label = 'Directional Light'
    bl_description = 'Directional light (--dir-light dx dy dz rx ry rz); use one node per light'

    light_object: PointerProperty(
        name="Sun",
        description="Take the direction (local -Z axis) and radiance (color * strength) from this sun light",
        type=Object,
        poll=sun_poll,
    ) # type: ignore

    direction: FloatVectorProperty(
        name="Direction",
        description="Direction the light travels in",
        size=3,
        subtype='XYZ',
        default=(0.0, 0.0, -1.0),
    ) # type: ignore

    color: FloatVectorProperty(
        name="Color",
        size=3,
        subtype='COLOR',
        default=(1.0, 1.0, 1.0),
        min=0.0,
    ) # type: ignore

    strength: FloatProperty(
        name="Strength",
        default=1.0,
        min=0.0,
    ) # type: ignore

    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')

    def get_light(self):
        """Returns (direction, radiance) from the sun object or the node values."""
        obj = self.light_object
        if obj is None:
            direction = Vector(self.direction)
            radiance = Vector(self.color) * self.strength
        else:
            # Blender lights shine along their local -Z axis
            direction = obj.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))
            radiance = Vector(obj.data.color) * obj.data.energy
        if direction.length == 0.0:
            raise ValueError("the light direction must not be zero")
        return tuple(direction.normalized()), tuple(radiance)

    def generate_code(self):
        direction, radiance = self.get_light()
        command = ["--dir-light"]
        command.extend(format_float(v) for v in direction)
        command.extend(format_float(v) for v in radiance)
        return command

    def draw_buttons(self, context, layout):
        col = layout.column()
        col.prop(self, "light_object")
        col = layout.column()
        # the values are taken from the sun object when one is set
        col.enabled = self.light_object is None
        col.prop(self, "direction")
        col.prop(self, "color")
        col.prop(self, "strength")

##################################################Utility###################################################################
# class HayStackMerge2Node(HayStackBaseNode):
#     bl_idname = 'HayStackMerge2NodeType'
#     bl_label = 'Merge2'
#     bl_description = 'Merge2'
   
#     def init(self, context):
#         self.inputs.new('HayStackCommandSocketType', 'Data 1')
#         self.inputs.new('HayStackCommandSocketType', 'Data 2')
#         self.outputs.new('HayStackCommandSocketType', 'Command')
        
#     def updateNode(self):
#         self.output_data = str(self.inputs['Data 1'].value) + " " + str(self.inputs['Data 2'].value)

# class HayStackMerge4Node(HayStackBaseNode):
#     bl_idname = 'HayStackMerge4NodeType'
#     bl_label = 'Merge4'
#     bl_description = 'Merge4'
   
#     def init(self, context):
#         self.inputs.new('HayStackCommandSocketType', 'Data 1')
#         self.inputs.new('HayStackCommandSocketType', 'Data 2')
#         self.inputs.new('HayStackCommandSocketType', 'Data 3')
#         self.inputs.new('HayStackCommandSocketType', 'Data 4')
#         self.outputs.new('HayStackCommandSocketType', 'Command')
        
#     def updateNode(self):
#         self.output_data = str(self.inputs['Data 1'].value) + " " + str(self.inputs['Data 2'].value)  + " " + \
#             str(self.inputs['Data 3'].value) + " " + str(self.inputs['Data 4'].value)
        
##########################################Output#################################################
class HayStackOutputImageNode(HayStackBaseNode):
    bl_idname = 'HayStackOutputImageNodeType'
    bl_label = 'Output Image'
    bl_description = 'HayStack Output Image (-o, -res; hsViewer/hsOffline only, ignored by hsBlender)'

    image_file_name: StringProperty(
        name="Name",
        description="Output image file name (-o); ignored by hsBlender",
        default="output.png",
        subtype="FILE_NAME",
        #update = update_property
    ) # type: ignore

    dir_path: StringProperty(
        name="Path",
        default="",
        subtype="DIR_PATH",        
        #update = update_property
    ) # type: ignore

    dir_path_remote: StringProperty(
        name="Path",
        default="",
        #update = update_property
    ) # type: ignore        

    resolution: IntVectorProperty(
        name="Resolution",
        description="Image size (-res); ignored by hsBlender, which renders the size of the Blender view",
        size=2,
        subtype='XYZ',
        default=(800, 600),
        #update = update_property
    ) # type: ignore            
    
    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')  
    
    def generate_code(self):
        command = []
        dir_path = self.get_dir_path()
        sep = "/" if dir_path and not dir_path.endswith(("/", "\\")) else ""
        command.append("-o")
        command.append(dir_path + sep + str(self.image_file_name))
        command.append("-res")
        command.append(str(self.resolution[0]))
        command.append(str(self.resolution[1]))
        return command

    def draw_buttons(self, context, layout):
        col = layout.column()
        col.prop(self, "image_file_name")

        self.draw_dir_path(layout)

        col = layout.column()
        col.prop(self, "resolution")                
##################################################Render###################################################################
class HayStackRenderBaseNode(HayStackBaseNode):
    bl_idname = 'HayStackRenderBaseNodeType'
    bl_label = 'RenderBase'
    bl_description = 'HayStack Render'
    
    file_path: StringProperty(
        name="Path",
        default="",
        subtype="FILE_PATH",        
        #update = update_property
    ) # type: ignore

    file_path_remote: StringProperty(
        name="Path",
        default="",
        #update = update_property
    ) # type: ignore        
    
    def initNode(self, context):
        self.inputs.new('HayStackCommandSocketType', 'Commands').link_limit = 100

    def generate_code(self):
        command = []
        # command.append(self.get_file_path())
        return command

    def draw_buttons(self, context, layout):
        self.draw_file_path(layout)

    def generate_code_interactive(self, auto_gen_enabled=False):
        """A render node gives the whole command line it ends (as 'Generate Tree Code')."""
        return [command_line(self.id_data.generate_command_tokens(render_node=self))]

def renderengine_server_settings(scene):
    """Server settings of the BRaaS-HPC-RenderEngine add-on in scene, or None when it is not enabled."""
    renderengine = getattr(scene, "braas_hpc_renderengine", None) if scene is not None else None
    return getattr(renderengine, "server_settings", None) if renderengine is not None else None

class HayStackRenderBRAASHPCNode(HayStackRenderBaseNode):
    """BRAAS HPC rendering output node"""
    bl_idname = 'HayStackRenderBRAASHPCNodeType'
    bl_label = 'hsBlender(BRaaS-HPC)'
    bl_description = 'HayStack Render BRAAS HPC'

    # Unused (hsBlender listens on all interfaces, it has no -server option) and
    # not drawn; kept registered for files saved by older versions.
    hostname: StringProperty(
        name="Hostname",
        default="localhost",
        description="Unused: hsBlender listens on all interfaces (kept for older files)",
    ) # type: ignore

    port: IntProperty(
        name="Port",
        default=8000,
        min=1,
        max=65535,
        description="Port hsBlender listens on (-port). Used only when the BRaaS-HPC-RenderEngine "
                    "add-on is not enabled; otherwise its Port scene setting is used",
    ) # type: ignore

    def get_port(self, scene=None):
        """Port hsBlender listens on: the Port of the BRaaS-HPC-RenderEngine add-on (scene
        setting) when it is enabled, otherwise the port of this node."""
        settings = renderengine_server_settings(scene if scene is not None else bpy.context.scene)
        if settings is not None and hasattr(settings, "braas_hpc_renderengine_port"):
            return settings.braas_hpc_renderengine_port
        return self.port

    def generate_code(self):
        """Generate BRAAS HPC render loop code"""
        # hsBlender listens on all interfaces; it has no -server option
        # (the hostname is used by the client, i.e. the SSH tunnel)
        return ["-port", str(self.get_port())]

    def draw_buttons(self, context, layout):
        self.draw_file_path(layout)

        col = layout.column(align=True)
        settings = renderengine_server_settings(getattr(context, "scene", None))
        if settings is not None and hasattr(settings, "braas_hpc_renderengine_port"):
            # the port of the BRaaS-HPC-RenderEngine add-on is used: edit that one
            col.prop(settings, "braas_hpc_renderengine_port", text="Port")
            col.label(text="From BRaaS-HPC-RenderEngine", icon='INFO')
        else:
            col.prop(self, "port")
        # settings of the tree that a running server does not use before it is started again
        from . import scene_update
        scene_update.draw_restart(layout, self.id_data, short=True)

class HayStackRenderViewerNode(HayStackRenderBaseNode):
    bl_idname = 'HayStackRenderViewerNodeType'
    bl_label = 'hsViewer'
    bl_description = 'HayStack Render hsViewer'
    
class HayStackRenderViewerQTNode(HayStackRenderBaseNode):
    bl_idname = 'HayStackRenderViewerQTNodeType'
    bl_label = 'hsViewerQT'
    bl_description = 'HayStack Render hsViewerQT'

class HayStackRenderOfflineNode(HayStackRenderBaseNode):
    bl_idname = 'HayStackRenderOfflineNodeType'
    bl_label = 'hsOffline'
    bl_description = 'HayStack Render hsOffline'

##################################################Property###################################################################    
class HayStackPropertiesNode(HayStackBaseNode):
    bl_idname = 'HayStackPropertiesNodeType'
    bl_label = 'Properties'
    bl_description = 'HayStack Properties'


    # } else if (arg == "--num-frames") {
    #   fromCL.numFramesAccum = std::stoi(av[++i]);
    num_frames: IntProperty(
        name="Num. frames",
        description="Frames accumulated before each image is sent (1 for interactive use)",
        default=1,
        min=1,
        #update = update_property
    ) # type: ignore

    # } else if (arg == "-spp" || arg == "-ppp" || arg == "--paths-per-pixel") {
    #   fromCL.spp = std::stoi(av[++i]);
    paths_per_pixel: IntProperty(
        name="Paths per pixel",
        default=1,
        min=1,
        #update = update_property
    ) # type: ignore
    # } else if (arg == "-mum" || arg == "--merge-unstructured-meshes" || arg == "--merge-umeshes") {
    #   fromCL.mergeUnstructuredMeshes = true;
    # } else if (arg == "--no-mum") {
    #   fromCL.mergeUnstructuredMeshes = false;
    merge_umeshes: BoolProperty(
        name="Merge umeshes",
        default=False,
        #update = update_property
    ) # type: ignore
    # } else if (arg == "--default-radius") {
    #   loader.defaultRadius = std::stof(av[++i]);
    default_radius: FloatProperty(
        name="Default Radius",
        description="Radius of spheres without a radius (written before the data, it applies only to data after it)",
        default=0.1,
        #update = update_property,
    ) # type: ignore
    # } else if (arg == "--measure") {
    #   fromCL.measure = true;
    measure: BoolProperty(
        name="Measure",
        description="Measure the render performance (hsViewer/hsOffline; ignored by hsBlender)",
        default=False,
        #update = update_property
    ) # type: ignore
    # } else if (arg == "-o") {
    #   fromCL.outFileName = av[++i];
    # } else if (arg == "--camera") {
    #   fromCL.camera.vp.x = std::stof(av[++i]);
    #   fromCL.camera.vp.y = std::stof(av[++i]);
    #   fromCL.camera.vp.z = std::stof(av[++i]);
    #   fromCL.camera.vi.x = std::stof(av[++i]);
    #   fromCL.camera.vi.y = std::stof(av[++i]);
    #   fromCL.camera.vi.z = std::stof(av[++i]);
    #   fromCL.camera.vu.x = std::stof(av[++i]);
    #   fromCL.camera.vu.y = std::stof(av[++i]);
    #   fromCL.camera.vu.z = std::stof(av[++i]);
    # } else if (arg == "-fovy") {
    #   fromCL.camera.fovy = std::stof(av[++i]);
    # } else if (arg == "-xf") {
    #   fromCL.xfFileName = av[++i];
    # } else if (arg == "-res") {
    #   fromCL.fbSize.x = std::stoi(av[++i]);
    #   fromCL.fbSize.y = std::stoi(av[++i]);
    # } else if (arg == "-ndg") {
    #   fromCL.ndg = std::stoi(av[++i]);
    #   (mj/blender: also sets the data mode, 1 = replicated, more = parallel)
    ndg: IntProperty(
        name="ndg",
        description="Num data groups (0 = automatic: with Data Parallel one per rank, otherwise 1). "
                    "When set, it also selects the data mode (1 = replicated, more = parallel)",
        default=0,
        min=0,
        #update = update_property
    ) # type: ignore
    # } else if (arg == "-dp" || arg == "--data-parallel") {
    # } else if (arg == "-dr" || arg == "--data-replicated") {
    #   (mj/blender only; with more than one rank hayStack aborts without -ndg, -dp or -dr)
    data_mode: EnumProperty(
        name="Data Mode",
        description="Data parallel or replicated (used when ndg is 0; mj/blender only, "
                    "the newer hayStack has one data group unless ndg is set)",
        items=[
            ('DATA_PARALLEL', "Data Parallel", "-dp: the data is distributed over the ranks (one data group per rank)"),
            ('DATA_REPLICATED', "Data Replicated", "-dr: every rank loads all data"),
        ],
        default='DATA_PARALLEL',
    ) # type: ignore
    # } else if (arg == "-sg" || arg == "--single-gpu") {
    single_gpu: BoolProperty(
        name="Single GPU",
        description="-sg: use one GPU per rank (mj/blender only)",
        default=False,
    ) # type: ignore
    # } else if (arg == "-dpr") {
    #   fromCL.dpr = std::stoi(av[++i]);
    dpr: IntProperty(
        name="dpr",
        description="Data groups per rank (0 = automatic)",
        default=0,
        min=0,
        #update = update_property
    ) # type: ignore
    # } else if (arg == "-nhn" || arg == "--no-head-node") {
    #   fromCL.createHeadNode = false;
    # } else if (arg == "-hn" || arg == "-chn" ||
    #            arg == "--head-node" || arg == "--create-head-node") {
    #   fromCL.createHeadNode = true;
    create_head_node: BoolProperty(
        name="Head node",
        default=False,
        #update = update_property
    ) # type: ignore
    # } else if (arg == "--no-bg") { ... } else if (arg == "-bg") {
    background: BoolProperty(
        name="Background",
        description="Render the background (off: --no-bg, mj/blender only)",
        default=True,
    ) # type: ignore
    # } else if (arg == "-cm" || arg == "--color-map") {
    color_map_enable: BoolProperty(
        name="Color Map",
        description="Select the color map for color-mapped data (-cm, mj/blender only)",
        default=False,
    ) # type: ignore
    color_map: IntProperty(
        name="Color Map",
        description="Index of hayStack's built-in color map (-cm)",
        default=0,
        min=0,
    ) # type: ignore
    # } else if (arg == "--ambient") {
    ambient_enable: BoolProperty(
        name="Ambient",
        description="Set the ambient radiance (--ambient, mj/blender only; hayStack default 0.6)",
        default=False,
    ) # type: ignore
    ambient: FloatProperty(
        name="Ambient",
        description="Ambient radiance (--ambient)",
        default=0.6,
        min=0.0,
    ) # type: ignore
    # } else if (arg == "-anari" || arg == "--hanari") { ... } else if (arg == "-native") {
    backend: EnumProperty(
        name="Backend",
        description="Rendering backend (mj/blender uses ANARI by default; the newer hsBlender native barney, "
                    "or ANARI when built without barney, e.g. the LUMI CPU build)",
        items=[
            ('DEFAULT', "Default", "No option: the default backend of the hayStack version"),
            ('ANARI', "ANARI", "-anari: render through ANARI"),
            ('NATIVE', "Native", "-native: render with barney directly (needs a hayStack built with barney)"),
        ],
        default='DEFAULT',
    ) # type: ignore

    def initNode(self, context):
        self.outputs.new('HayStackCommandSocketType', 'Command')

    def generate_code(self):
        deployed = self.haystack_version() == HAYSTACK_VERSION_DEPLOYED

        command = []
        command.append("--num-frames")
        command.append(str(self.num_frames))
        command.append("--paths-per-pixel")
        command.append(str(self.paths_per_pixel))
        command.append("--default-radius")
        command.append(str(round(self.default_radius, 7)))

        # Data mode: -ndg N also selects it (mj/blender); otherwise -dp/-dr, so that
        # hayStack (mj/blender) does not abort when run with more than one rank.
        if self.ndg > 0:
            command.append("-ndg")
            command.append(str(self.ndg))
        elif deployed:
            command.append("-dp" if self.data_mode == 'DATA_PARALLEL' else "-dr")
        command.append("-dpr")
        command.append(str(self.dpr))

        if self.merge_umeshes:
            command.append("--merge-umeshes")
        else:
            command.append("--no-mum")

        if self.measure:
            command.append("--measure")

        if self.create_head_node:
            command.append("--create-head-node")

        # options the newer hsBlender (mj/blender_cycles) does not know: it aborts on them
        if self.single_gpu:
            self.require_version(HAYSTACK_VERSION_DEPLOYED, "Single GPU (-sg)")
            command.append("-sg")
        if not self.background:
            self.require_version(HAYSTACK_VERSION_DEPLOYED, "Background off (--no-bg)")
            command.append("--no-bg")
        if self.color_map_enable:
            self.require_version(HAYSTACK_VERSION_DEPLOYED, "Color Map (-cm)")
            command.append("-cm")
            command.append(str(self.color_map))
        if self.ambient_enable:
            self.require_version(HAYSTACK_VERSION_DEPLOYED, "Ambient (--ambient)")
            command.append("--ambient")
            command.append(format_float(self.ambient))
        if self.backend == 'ANARI':
            command.append("-anari")
        elif self.backend == 'NATIVE':
            # mj/blender, and mj/blender_cycles with the NanoVDB fix patch
            command.append("-native")

        return command

    def draw_buttons(self, context, layout):
        deployed = self.haystack_version() == HAYSTACK_VERSION_DEPLOYED

        col = layout.column()
        col.prop(self, "num_frames")
        col.prop(self, "paths_per_pixel")
        col.prop(self, "merge_umeshes")
        col.prop(self, "default_radius")
        col.prop(self, "measure")
        col.prop(self, "ndg")
        row = col.row()
        row.enabled = deployed and self.ndg == 0
        row.prop(self, "data_mode", text="")
        col.prop(self, "dpr")
        col.prop(self, "create_head_node")
        col.prop(self, "backend")

        # mj/blender only options
        col = layout.column()
        col.enabled = deployed
        col.prop(self, "single_gpu")
        col.prop(self, "background")
        row = col.row(align=True)
        row.prop(self, "color_map_enable", text="")
        sub = row.row()
        sub.enabled = self.color_map_enable
        sub.prop(self, "color_map")
        row = col.row(align=True)
        row.prop(self, "ambient_enable", text="")
        sub = row.row()
        sub.enabled = self.ambient_enable
        sub.prop(self, "ambient")
##################################################OPERATOR###################################################################
class HAYSTACK_OT_GenerateCodeTree(Operator):
    """Generate Command Line from node tree"""
    bl_idname = "haystack_composer.generate_code_tree"
    bl_label = "Generate Tree Code"
    bl_options = {'REGISTER', 'UNDO'}
    
    @classmethod
    def poll(cls, context):
        space = context.space_data
        return space is not None and space.type == 'NODE_EDITOR' and space.tree_type == HAYSTACK_TREE_TYPE

    def execute(self, context):
        tree = context.space_data.edit_tree
        if not tree:
            self.report({'ERROR'}, "No active node tree")
            return {'CANCELLED'}

        try:
            text_name = tree.generate_command_code()
        except ValueError as e:
            # e.g. no render (output) node in the tree
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}

        # With local paths, write the .xf files of the transfer function materials
        # (remote .xf files must be uploaded, see 'Write XF File').
        written = []
        if not is_remote():
            for node in tree.nodes:
                if isinstance(node, HayStackTransferFunctionNode) and node.material is not None and node.file_path:
                    try:
                        written.append(node.write_xf())
                    except (ValueError, OSError) as e:
                        self.report({'WARNING'}, f"{node.name}: writing the .xf file failed: {e}")

        message = f"Generated code in text block '{text_name}'"
        if written:
            message += f", wrote {', '.join(written)}"
        self.report({'INFO'}, message)

        # The command runs on the cluster (command.sh, Linux): local Windows paths are
        # only right for the Windows build of hayStack on this workstation.
        windows_paths = LAST_WINDOWS_PATHS.get(tree.name, [])
        if windows_paths:
            shown = ", ".join(windows_paths[:3]) + (", ..." if len(windows_paths) > 3 else "")
            self.report({'WARNING'}, f"The command uses Windows paths ({shown}): they do not exist on the "
                        "cluster (Linux). Enable Remote Access in the add-on preferences and select the "
                        "files on the cluster.")

        return {'FINISHED'}

##################################################CATEGORY###################################################################    
# Define a new node category
class HayStackComposerNodeCategory(NodeCategory):
    """Add-menu category shown only in HayStack Composer trees."""
    @classmethod
    def poll(cls, context):
        space = context.space_data
        return space is not None and getattr(space, 'tree_type', None) == HAYSTACK_TREE_TYPE

# List of node categories in a tuple (identifier, name, description, items)
haystack_node_categories = [
    HayStackComposerNodeCategory("HAYSTACK_DATALOADER_NODES", "DataLoader", items=[
        NodeItem("HayStackLoadUMeshNodeType"),
        NodeItem("HayStackLoadOBJNodeType"),
        NodeItem("HayStackLoadMiniNodeType"),
        NodeItem("HayStackLoadSpheresNodeType"),
        NodeItem("HayStackLoadTSTriNodeType"),
        NodeItem("HayStackLoadNanoVDBNodeType"),
        NodeItem("HayStackLoadRAWVolumeNodeType"),        
        NodeItem("HayStackLoadBoxesNodeType"),
        NodeItem("HayStackLoadCylindersNodeType"),
        NodeItem("HayStackLoadSpatiallyPartitionedUMeshNodeType"),
        NodeItem("HayStackLoadCapsulesNodeType"),
        NodeItem("HayStackLoadTAMRNodeType"),
        NodeItem("HayStackLoadIsoDumpNodeType"),
        NodeItem("HayStackLoadRGBTrisNodeType"),
        NodeItem("HayStackLoadBinaryNodeType"),
        NodeItem("HayStackLoadMaterialsTestNodeType"),
        NodeItem("HayStackLoadGadgetNodeType"),
    ]),

    HayStackComposerNodeCategory("HAYSTACK_SCENE_NODES", "Scene", items=[
        NodeItem("HayStackCameraNodeType"),
        NodeItem("HayStackTransferFunctionNodeType"),
        NodeItem("HayStackEnvMapNodeType"),
        NodeItem("HayStackDirLightNodeType"),
    ]),

    # HayStackUtilityCategory("HAYSTACK_UTILITY_NODES", "Utility", items=[
    #     NodeItem("HayStackMerge2NodeType"),
    #     NodeItem("HayStackMerge4NodeType"),
    # ]),
    
    HayStackComposerNodeCategory("HAYSTACK_PROPERTY_NODES", "Property", items=[
        NodeItem("HayStackPropertiesNodeType"),
        NodeItem("HayStackOutputImageNodeType"),
    ]),

    HayStackComposerNodeCategory("HAYSTACK_OUTPUT_NODES", "Output", items=[
        NodeItem("HayStackRenderBRAASHPCNodeType"),
        NodeItem("HayStackRenderViewerNodeType"),
        NodeItem("HayStackRenderViewerQTNodeType"),
        NodeItem("HayStackRenderOfflineNodeType"),        
    ]),    

    # HayStackComposerNodeCategory("HAYSTACK_RENDER_NODES", "Render", items=[
    # ]),    
]

#####################################################################################################################    

# Registering
classes = [
    HayStackComposerNodeTree, 
    HayStackCommandSocket,
    HayStackBaseNode,

    #Loading
    HayStackLoadUMeshNode,
    HayStackLoadOBJNode,
    HayStackLoadMiniNode,
    HayStackLoadSpheresNode,
    HayStackLoadTSTriNode,
    HayStackLoadNanoVDBNode,
    HayStackLoadRAWVolumeNode,
    HayStackLoadBoxesNode,
    HayStackLoadCylindersNode,
    HayStackLoadSpatiallyPartitionedUMeshNode,
    HayStackLoadCapsulesNode,
    HayStackLoadTAMRNode,
    HayStackLoadIsoDumpNode,
    HayStackLoadRGBTrisNode,
    HayStackLoadBinaryNode,
    HayStackLoadMaterialsTestNode,
    HayStackLoadGadgetNode,

    #Render
    HayStackRenderBRAASHPCNode,
    HayStackRenderViewerNode,
    HayStackRenderViewerQTNode,
    HayStackRenderOfflineNode,

    #Property
    HayStackPropertiesNode,

    #Utility
    # HayStackMerge2Node,
    # HayStackMerge4Node,

    #Scene
    HayStackCameraNode,
    HayStackTransferFunctionNode,
    HayStackEnvMapNode,
    HayStackDirLightNode,

    #Output
    HayStackOutputImageNode,

    #Other
    HAYSTACK_OT_update_remote_files,
    HAYSTACK_PG_remote_files,
    HAYSTACK_UL_remote_files,
    HAYSTACK_PT_remote_file_path_node,
    HAYSTACK_OT_tf_create_material,
    HAYSTACK_OT_tf_write_xf,
    HAYSTACK_OT_GenerateCodeTree,
    HAYSTACK_OT_GenerateCodeNode,
    HAYSTACK_PT_ComposerPanel,
    ]

def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    Scene.haystack_tree = PointerProperty(type=HayStackComposerNodeTree)

    # Register the node categories
    register_node_categories("HAYSTACK_CATEGORIES", haystack_node_categories)

    Scene.haystack_remote_list = CollectionProperty(type=HAYSTACK_PG_remote_files)
    Scene.haystack_remote_list_index = IntProperty(default=-1)
    Scene.haystack_remote_path = StringProperty(name="Remote path", default="/")

def unregister():
    # Stop the auto-generate timer, it must not outlive the add-on
    if bpy.app.timers.is_registered(auto_generate_timer):
        bpy.app.timers.unregister(auto_generate_timer)

    # Unregister the node categories first
    unregister_node_categories("HAYSTACK_CATEGORIES")

    # Remove the scene properties before their types are unregistered
    del Scene.haystack_tree

    del Scene.haystack_remote_list
    del Scene.haystack_remote_list_index
    del Scene.haystack_remote_path

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
