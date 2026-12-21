# BRaaS-HPC-HayStack Composer

A Blender add-on that composes [hayStack](https://github.com/ingowald/haystack) command lines in a node editor. hayStack is a data-parallel renderer built on Barney. You connect data, scene and property nodes to an output node, and the add-on writes the hayStack command into a Blender text block. You can run the command locally, or on an HPC cluster with [BRaaS-HPC](https://github.com/It4innovations/braas-hpc).

The add-on is developed by IT4Innovations National Supercomputing Center.

## Features

- **Node editor for hayStack commands.** One node per data file, light, camera or option set.
- **17 data loader nodes** for the hayStack loaders: unstructured meshes (UMesh, SpatiallyPartitionedUMesh), triangle meshes (OBJ, Mini, TSTri, RGBTris, VMD/HSMesh), particles and primitives (Spheres, Boxes, Cylinders, Capsules, Gadget), volumes (NanoVDB, RAWVolume, TAMR), iso-surface dumps (IsoDump) and a test scene (MaterialsTest).
- **Two hayStack versions.** The command is generated for the deployed hayStack or for the newer one. Options that the selected version does not know are refused with an error.
- **Blender objects as input.** The **Camera** node can take a Blender camera, the **Directional Light** node a Blender sun light.
- **Transfer functions** are edited as a Blender material and written to a hayStack `.xf` file.
- **Local or remote paths.** With the BRaaS-HPC add-on, you can browse the file system of the cluster and pick remote files.
- **Errors name the node.** When a node has invalid settings, the error message starts with the name of the node.

## Requirements

- **Blender** 5.2 or newer (tested with Blender 5.2.5 LTS and 5.3.0).
- **hayStack** on the machine that runs the command (the executable `hsBlender`, `hsViewer`, `hsViewerQT` or `hsOffline`).
- **Optional:** the [BRaaS-HPC](https://github.com/It4innovations/braas-hpc) add-on, to browse remote files on the cluster. Without it, the add-on works with local paths only.
- **Optional:** the BRaaS-HPC-RenderEngine add-on, for interactive rendering with `hsBlender`. When it is enabled, the **hsBlender(BRaaS-HPC)** node takes the port from it.

## Installation

1. Download `braas-hpc-haystack-composer-v5.2.0.zip` from the release.
2. In Blender, open **Edit > Preferences > Add-ons**, then choose **Install from Disk...** in the drop-down menu (**˅**) in the top-right corner, and select the zip file.
3. Enable **BRaaS-HPC-HayStackComposer**.

To build the zip from the sources, zip the folder `addons/braas_hpc_haystack_composer`, so that the zip contains the folder `braas_hpc_haystack_composer/`.

## Quick start

1. Switch an area to the **Node Editor** (`Shift+F3`) and select **HayStack Composer** as the tree type in the header. Click **New** to create a tree.
2. Press `N` to open the sidebar and open the **HAYSTACK** tab. The **HAYSTACK Composer** panel is there.
3. Select the hayStack version in the **hayStack** field of the panel (see [hayStack versions](#haystack-versions)).
4. Press `Shift+A` and add nodes from the categories **DataLoader**, **Scene**, **Property** and **Output**.
5. Set the file of each data node, and the executable **Path** of the output node.
6. Connect the **Command** outputs of all nodes to the **Commands** input of the output node. The input accepts up to 100 links.
7. Click **Generate Tree Code**. The command is written to the text block `<tree name>_command_tree.cmd`. Open it in the **Text Editor**.

The command has this structure:

```
<output node Path> <options of the Scene and Property nodes> <data URLs of the DataLoader nodes>
```

Options come before the data, because hayStack applies options such as `--default-radius` only to the data after them.

Use one output node per tree. If a tree has more than one, **Generate Tree Code** uses only the first one found. **Generate Node Code** on an output node writes the command that ends at that node.

## hayStack versions

The **hayStack** field in the **HAYSTACK Composer** panel selects the hayStack version the command is generated for:

| | mj/blender (deployed) | mj/blender_cycles (newer) |
|---|---|---|
| Use for | the hayStack deployed on the cluster, interactive rendering with BRaaS-HPC | offline rendering (`hsOffline`) |
| NanoVDB (`nvdb://`) | yes | yes |
| Gadget (`gadget://`) | no | yes |
| Environment Map (`-env`) | yes | no (its `hsBlender` ignores `-env`) |
| Data Mode (`-dp`, `-dr`) | yes; `-dp` is added when no data mode is set | no; one data group unless **ndg** is set |
| Single GPU, Background off, Color Map, Ambient (`-sg`, `--no-bg`, `-cm`, `--ambient`) | yes | no |
| Backend **Native** (`-native`) | yes | yes |
| BRaaS-HPC interactive rendering | yes | no |

When you select the newer version, the panel shows a warning: its `hsBlender` uses the old hayStack protocol and does not work with BRaaS-HPC interactive rendering (BRaaS-HPC-RenderEngine).

When a node uses a feature that the selected version does not have, **Generate Tree Code** stops with an error, for example `Gadget: gadget:// needs hayStack mj/blender_cycles (newer); ...`.

## Panels

**HAYSTACK Composer** (sidebar, **HAYSTACK** tab):

- **hayStack**: the hayStack version.
- **Generate Tree Code**: writes the command of the whole tree to `<tree name>_command_tree.cmd`. With local paths, it also writes the `.xf` files of all **TransferFunction** nodes that have a material.
- **Active Node**: the name of the selected node.
- **Generate Node Code**: writes the code of the selected node to `<tree name>_command_node.cmd`: its own options or data URL (for example `-xf /data/tf.xf`), or, for an output node, the whole command that ends at that node. An error in the node is reported and the text block is left unchanged.
- **Auto Generate Node Code**: while it is on, the code of the selected node is written to the same text block **Auto Generate Node Code FPS** times per second, so you can watch it in the **Text Editor** while you edit the node.

**Running Server** (sidebar, **HAYSTACK** tab, trees with an **hsBlender** node): **Apply Scene**, **Reload Data**, **Auto Apply**, **Delay** and **Release Old Scene First**, see [Changing the scene of a running server](#changing-the-scene-of-a-running-server).

**Remote** (sidebar, **Node** tab): the remote file browser. It is shown when remote paths are enabled and a HayStack node is selected. See [Remote files](#remote-files).

## Nodes

`N@` is the number of parts (**Parts**). hayStack splits the data into this many parts and distributes them over the data groups.

### DataLoader

| Node | Generates | Settings |
|---|---|---|
| **UMesh** | `<file>.umesh` | The file must end with `.umesh` (lower case). |
| **OBJ** | `<file>.obj` | The file must end with `.obj`. |
| **Mini** | `<file>.mini` | The file must end with `.mini`. |
| **Spheres** | `spheres://N@<file>:format=...` | **Format**: `xyz` (3 floats), `XYZ` (3 doubles), `xyzf` (position and scalar), `xyzi` (position and type), `pcr` (position, color, radius), `dlaf`. **Radius** (off: `--default-radius` of the Properties node), **Begin**, **Count**, **End**, **Skip Bytes** (header size, not for dlaf), **Skip** (dlaf only), **Map** (scalar range for colors, xyzf only). |
| **TSTri** | `ts.tri://N@<file>` | **Parts**, **Count** (0 = all triangles). |
| **NanoVDB** | `nvdb://1@<file>` | Always one part. The first grid of the file is loaded whole and placed by its own transform. **Parts**, **Spacing** and **Extract** are ignored (kept for files saved with older versions). |
| **RAWVolume** | `raw://N@<file>:format=...:dims=x,y,z:channels=1` | **Format**: `uint8`, `byte`, `float`, `f`, `uint16`, or `auto` (taken from the file name). **Dims** (off: read from `_<x>x<y>x<z>_` in the file name). **Channels**: 1, or 4 (color from the uint8 files `<file>.r`, `.g`, `.b`). **Extract**: lower corner and size of a sub-volume (size 0 = up to the end). **IsoValue**: extract an iso-surface. |
| **Boxes** | `boxes://N@<file>` | **Parts**, **Begin**. |
| **Cylinders** | `cylinders://N@<file>:translate=x,y,z` | `.swc` neuron files or `.raw` transforms. **Sample** loads the built-in sample. **Scale** and **Translate** apply to `.swc` files. hayStack loads the whole file in every part. |
| **SpatiallyPartitionedUMesh** | `spumesh://<prefix>` | Loads `<prefix>.domains` and `<prefix>_00000.umesh`, ... |
| **Capsules** | `capsules://N@<file>` | `.caps` files. **Parts**, **Begin**, **Count**. |
| **TAMR** | `tamr://<file>` | AMR volume. It cannot be split into parts. |
| **IsoDump** | `iso-dump://N@<prefix>` | Part i is read from `<prefix><i>.vertex_coords.f3`, `.vertex_scalars.f1` and `.triangle_indices.i3`. **Map From**: scalar range for colors. |
| **RGBTris** | `rgbtris://N@<file>` | Triangles with per-vertex colors (`.rgbtris`). |
| **VMD/HSMesh** | `vmdspheres://N@<file>.vmdspheres`, ... | **Format**: `vmdspheres`, `vmdcyls`, `vmdmesh`, `hsmesh`. The file must have the matching extension. Only `vmdspheres` can be split into parts. |
| **MaterialsTest** | `materialsTest://N@` | Built-in test scene: 10x10 spheres of varying roughness and metallic. |
| **Gadget** | `gadget://<file>:format=spheres` | Newer hayStack only. **Format**: `spheres` or `nanovdb` (density grid, with **Grid** resolution). **Radius**, **ParticleType**, and the Gadget I/O settings **MaxMemSize**, **BufferSize**, **PartAllocFactor** (written only when changed). |

Keys are added only when they are set, for example `:radius=1.0` or `:count=1000`. A URL without keys that ends with an extension hayStack dispatches by (such as `boxes://x.raw`) gets the key `:nodispatch=1`, so that hayStack uses the loader of the node.

### Scene

| Node | Generates | Settings |
|---|---|---|
| **Camera** | `--camera vpx vpy vpz vix viy viz vux vuy vuz -fovy <deg>` | Set a perspective Blender camera in **Camera** to take the position, target (focus distance or 1 ahead), up vector and vertical field of view from it. Otherwise set **vp**, **vi**, **vu** and **fovy**. Ignored by `hsBlender`, which uses the Blender view. |
| **TransferFunction** | `-xf <file>` | **Create Material** creates a material with a Color Ramp, a Float Curve (opacity) and the values **DomainX**, **DomainY** and **Base Density**. **Write XF File** writes the material to the local **XF** file. |
| **Environment Map** | `-env <file>.mini` | Deployed hayStack only. |
| **Directional Light** | `--dir-light dx dy dz r g b` | Set a Blender sun light in **Sun** to take the direction and color * strength from it. Otherwise set **Direction**, **Color** and **Strength**. Use one node per light. |

### Property

| Node | Generates | Settings |
|---|---|---|
| **Properties** | `--num-frames`, `--paths-per-pixel`, `--default-radius`, `-ndg` or `-dp`/`-dr`, `-dpr`, `--merge-umeshes` or `--no-mum`, ... | **Num. frames** (1 for interactive use), **Paths per pixel**, **Merge umeshes**, **Default Radius**, **Measure** (`--measure`, ignored by hsBlender), **ndg** (number of data groups, 0 = automatic), **Data Mode** (Data Parallel `-dp` or Data Replicated `-dr`, used when ndg is 0), **dpr** (data groups per rank), **Head node** (`--create-head-node`), **Backend** (Default, ANARI `-anari`, Native `-native`). Deployed hayStack only: **Single GPU** (`-sg`), **Background** (off: `--no-bg`), **Color Map** (`-cm`), **Ambient** (`--ambient`). |
| **Output Image** | `-o <Path>/<Name> -res <x> <y>` | For hsViewer and hsOffline. Ignored by hsBlender, which renders the size of the Blender view. |

### Output

| Node | Generates |
|---|---|
| **hsBlender(BRaaS-HPC)** | `<Path> ... -port <port>`. hsBlender is the render server for BRaaS-HPC interactive rendering. |
| **hsViewer** | `<Path> ...` |
| **hsViewerQT** | `<Path> ...` |
| **hsOffline** | `<Path> ...` |

**Path** is the hayStack executable.

The **hsBlender(BRaaS-HPC)** node shows **Path** and **Port**:

- When the BRaaS-HPC-RenderEngine add-on is enabled, **Port** is its scene setting **Render Properties > Server > Port**, with the note *From BRaaS-HPC-RenderEngine*. Changing it in the node changes that scene setting, so hsBlender and the render engine use the same port.
- Otherwise **Port** is the port of the node (default 8000, the default of BRaaS-HPC-RenderEngine).

hsBlender listens on all network interfaces, so the node writes no host name. The **Hostname** setting of older versions is no longer shown or used.

## Paths

- Each node has a local **File** and a remote **File**. The add-on preference selects which one is used.
- A path must not contain `:`, because `:` separates the keys of a hayStack URL.
- On Windows, the drive colon of a local path is written as `$` (`C:/data/x.raw` becomes `C$/data/x.raw`). The Windows build of hayStack turns it back into `:`.
- With remote paths (or Blender on Linux), the command runs with bash on the cluster (`command.sh`), so every argument is quoted for the shell: paths with spaces or shell characters stay one argument. A leading `~/` is the home directory, also inside a data URL (`raw://~/data/x.raw` is written as `raw://"$HOME"/...`).
- **Generate Tree Code** warns when the command contains Windows paths: they do not exist on the cluster.
- hayStack recognizes some files only by their lower-case extension (`.umesh`, `.obj`, `.mini` and the VMD/HSMesh formats). The add-on checks the extension and reports a wrong one.

## Remote files

1. Install and enable the BRaaS-HPC add-on, and select a cluster preset in it.
2. In **Edit > Preferences > Add-ons > BRaaS-HPC-HayStackComposer**, enable **Remote Paths** under **Remote/Local**. The nodes now show the remote **File**.
3. Select a HayStack node. In the sidebar, open the **Node** tab and the **Remote** panel.
4. Enter the **Remote path** and click **Update remote files** to list it. Clicking it again lists the same folder again. Click a folder to open it, or `..` to go up. Click a file to set it as the remote **File** of the selected node. For the **Output Image** node, opening a folder sets its remote **Path**.

With remote paths, **Generate Tree Code** does not write `.xf` files. Click **Write XF File** (it writes the local **XF** file) and copy the file to the remote **File** of the **TransferFunction** node yourself.

## Example: volume rendering with hsOffline

1. Select **mj/blender (deployed)** in the **hayStack** field.
2. Add a **RAWVolume** node. Set the **File**, **Format** `float`, **Dims** `512, 512, 512` and **Parts** `4`.
3. Add a **TransferFunction** node. Click **Create Material**, edit the Color Ramp and the Float Curve of the material in the Shader Editor, and set the **XF** file.
4. Add a **Camera** node. Set **vp**, **vi**, **vu** and **fovy**, or a Blender camera in **Camera**.
5. Add an **Output Image** node. Set **Name**, **Path** and **Resolution**.
6. Add a **Properties** node. Set **Paths per pixel** to 16.
7. Add an **hsOffline** node and set its **Path** to the `hsOffline` executable.
8. Connect all nodes to the **Commands** input of **hsOffline** and click **Generate Tree Code**.

The text block then contains a command such as:

```
/path/to/hsOffline -xf /data/TFMaterial.xf --camera 0.0 -10.0 0.0 0.0 0.0 0.0 0.0 0.0 1.0 -fovy 30.0 -o /data/render.png -res 1920 1080 --num-frames 1 --paths-per-pixel 16 --default-radius 0.1 -dp -dpr 0 --no-mum raw://4@/data/volume.raw:format=float:dims=512,512,512:channels=1
```

The options appear in the order of the links.

## Changing the scene of a running server

hsBlender can replace its whole scene while it runs, so you can add, remove and change any nodes without starting it again:

1. Start hsBlender with the command from **Generate Tree Code**, and start the interactive rendering in Blender (BRaaS-HPC-RenderEngine).
2. Change the tree or the transfer function material.
3. Click **Apply Scene** in the **Running Server** panel (sidebar, **HAYSTACK** tab). The scene is written to the text block `<tree name>_command_scene.cmd`, which is set as the **Command Script** of BRaaS-HPC-RenderEngine and sent to the server. Do not edit this text: the server ignores a changed one.

- **Auto Apply** applies the scene when the tree has not changed for the **Delay**. An incomplete tree is not sent. Only one tree can use it.
- **Reload Data** makes the whole scene again and reads all data files again.
- **Release Old Scene First**: normally the old and the new scene are in the GPU memory together for a moment. With this option the server releases the old scene first. Use it when you replace data that fills the GPU memory.

How the server updates the scene:
- Only new or changed data files are read. A volume that is in both scenes stays in the GPU memory and is not uploaded again.
- The values of the **TransferFunction** material are part of the scene: you do not have to write and copy the `.xf` file. When only the transfer function changes, the update is immediate. Without a material, the server reads the `.xf` file.
- If the new scene has an error, for example a missing file, the server keeps the current scene. Its messages start with `@scene` in `command.log` of the job.
- The image stands still while the server reads new data.
- When the GPU memory is not sufficient, the renderer can end the server. Start it again in this case.

Start the server again after changing the port, **Head node** or **Single GPU**. The add-on shows **Restart server** on the **hsBlender** node and, with the reasons, in the **Running Server** panel. The settings are compared with the command of the running server (BRaaS-HPC-Interactive), or with the command generated last when the server was started in another way.

Requirements: hayStack `mj/blender` with the ANARI backend (not **Native**), built from sources that contain `viewer/blender/SceneServer.cpp`. An older hsBlender ignores the scene, and `command.log` has no `@scene` message.

# License
This software is licensed under the terms of the [GNU General Public License v3.0 or later](LICENSE).


# Acknowledgement
This work was supported by the Ministry of Education, Youth and Sports of the Czech Republic through the e-INFRA CZ (ID:90254).


# Development
AI agent harnesses were used for selected development, testing, and optimization tasks.
