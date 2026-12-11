# OpenFOAM `chtMultiRegionFoam` Unit-Cell Case

Generated directly from `Periastra CoolOps` CAD geometry (`ColdPlateCADSpec`).
Run on any Linux/WSL OpenFOAM v2312+/v11 installation:

```bash
blockMesh
topoSet
splitMeshRegions -cellZones -overwrite
chtMultiRegionFoam
```
