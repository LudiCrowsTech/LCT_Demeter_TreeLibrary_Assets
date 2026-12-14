# LCT Tree Library Assets

Archive of the CC0 assets used by **LCT Tree Library** (the leaf, frond and bark library of the
Demeter - Tree Generator add-on by LudiCrows Tech).

The library downloads its textures and plant models from three public sources: [Poly Haven](https://polyhaven.com),
[ambientCG](https://ambientcg.com) and [TextureCan](https://www.texturecan.com). If one of them goes offline or
removes an asset, the add-on downloads the same files from this mirror instead. The mirror is a fallback: by default
the add-on still prefers the original sources (preference *Download From*).

All mirrored assets are released under **CC0 1.0** (public domain dedication) by their authors. Credit is not
required, but it is listed below.

The assets come from Poly Haven, ambientCG and TextureCan under CC0 and are mirrored here as a backup for
LCT Tree Library. No endorsement by these sources is implied.

## How it works

- One archive per asset and resolution, named `<source>__<asset_id>__<res>.zip` (resolutions 1k, 2k, 4k, 8k, as far
  as the source offers them). Archives are published as release assets, one GitHub release per pack
  (`pack-base`, `pack-temperate`, `pack-mediterranean`, ...; assets that belong to no pack: `pack-extra`).
- Each archive holds `meta.json` (source, asset id, kind, page URL, license, authors, and the source metadata the
  add-on needs to process the asset offline) and `payload/` (the original asset files). Nothing else: no site
  renders, thumbnails or page text.
- `mirror.json` is the index: for every archive its file name, size, SHA-256 and release tag. The add-on reads it
  from this repository (`main` branch), keeps a copy bundled with the add-on for when GitHub is unreachable, and
  refuses any archive whose SHA-256 does not match.
- A published archive is never overwritten. If an asset changes at its source, the new archive gets a version
  suffix (`..._2k__v2.zip`); the index lists it first and keeps the older ones.
- Only assets whose license is on the allowlist in `sources.json` (CC0) are mirrored; any other license is refused.
- Archives larger than 1.9 GB are not mirrored (GitHub release asset limit is 2 GB); a release holds at most 1000.

## Assets

<!-- ASSETS:BEGIN -->

| Asset | Source | Kind | Author / credit | License |
| --- | --- | --- | --- | --- |
| [Bark005](https://ambientcg.com/a/Bark005) | ambientCG | bark | ambientCG | CC0 |
| [Bark014](https://ambientcg.com/a/Bark014) | ambientCG | bark | ambientCG | CC0 |
| [LeafSet019](https://ambientcg.com/a/LeafSet019) | ambientCG | atlas | ambientCG | CC0 |
| [LeafSet027](https://ambientcg.com/a/LeafSet027) | ambientCG | atlas | ambientCG | CC0 |
| [bark_brown_01](https://polyhaven.com/a/bark_brown_01) | Poly Haven | bark | Rob Tuytel | CC0 |
| [bark_brown_02](https://polyhaven.com/a/bark_brown_02) | Poly Haven | bark | Rob Tuytel | CC0 |
| [bark_platanus](https://polyhaven.com/a/bark_platanus) | Poly Haven | bark | Dimitrios Savva | CC0 |
| [bark_willow](https://polyhaven.com/a/bark_willow) | Poly Haven | bark | Dario Barresi, Dimitrios Savva | CC0 |
| [bark_willow_02](https://polyhaven.com/a/bark_willow_02) | Poly Haven | bark | Charlotte Baglioni | CC0 |
| [chinese_cedar_bark](https://polyhaven.com/a/chinese_cedar_bark) | Poly Haven | bark | Charlotte Baglioni | CC0 |
| [fern_02](https://polyhaven.com/a/fern_02) | Poly Haven | plant | Rob Tuytel, Rico Cilliers | CC0 |
| [fir_sapling](https://polyhaven.com/a/fir_sapling) | Poly Haven | plant | Rob Tuytel, Rico Cilliers | CC0 |
| [fir_tree_01](https://polyhaven.com/a/fir_tree_01) | Poly Haven | plant | Rob Tuytel, Rico Cilliers | CC0 |
| [island_tree_01](https://polyhaven.com/a/island_tree_01) | Poly Haven | plant | Rob Tuytel, Rico Cilliers | CC0 |
| [jacaranda_tree](https://polyhaven.com/a/jacaranda_tree) | Poly Haven | plant | Rob Tuytel, Rico Cilliers | CC0 |
| [japanese_camphor_bark](https://polyhaven.com/a/japanese_camphor_bark) | Poly Haven | bark | Charlotte Baglioni | CC0 |
| [japanese_cedar_bark](https://polyhaven.com/a/japanese_cedar_bark) | Poly Haven | bark | Charlotte Baglioni | CC0 |
| [japanese_hackberry_bark](https://polyhaven.com/a/japanese_hackberry_bark) | Poly Haven | bark | Charlotte Baglioni | CC0 |
| [japanese_sycamore](https://polyhaven.com/a/japanese_sycamore) | Poly Haven | bark | Charlotte Baglioni | CC0 |
| [japanese_zelkova_bark](https://polyhaven.com/a/japanese_zelkova_bark) | Poly Haven | bark | Charlotte Baglioni | CC0 |
| [jolcham_oak_bark_01](https://polyhaven.com/a/jolcham_oak_bark_01) | Poly Haven | bark | Charlotte Baglioni | CC0 |
| [knotted_pine_bark](https://polyhaven.com/a/knotted_pine_bark) | Poly Haven | bark | Dimitrios Savva | CC0 |
| [metasequoia_bark](https://polyhaven.com/a/metasequoia_bark) | Poly Haven | bark | Charlotte Baglioni | CC0 |
| [oak_veneer_02](https://polyhaven.com/a/oak_veneer_02) | Poly Haven | wood | Jenelle van Heerden | CC0 |
| [pachira_aquatica_01](https://polyhaven.com/a/pachira_aquatica_01) | Poly Haven | plant | Rob Tuytel, Rico Cilliers | CC0 |
| [palm_tree_bark](https://polyhaven.com/a/palm_tree_bark) | Poly Haven | bark | Dimitrios Savva, Rico Cilliers | CC0 |
| [pine_bark](https://polyhaven.com/a/pine_bark) | Poly Haven | bark | Dimitrios Savva | CC0 |
| [pine_sapling_medium](https://polyhaven.com/a/pine_sapling_medium) | Poly Haven | plant | Rob Tuytel, Rico Cilliers | CC0 |
| [pine_sapling_small](https://polyhaven.com/a/pine_sapling_small) | Poly Haven | plant | Rob Tuytel, Rico Cilliers | CC0 |
| [pine_tree_01](https://polyhaven.com/a/pine_tree_01) | Poly Haven | plant | Rob Tuytel, Rico Cilliers | CC0 |
| [rough_wood](https://polyhaven.com/a/rough_wood) | Poly Haven | wood | Rob Tuytel | CC0 |
| [sakura_bark](https://polyhaven.com/a/sakura_bark) | Poly Haven | bark | Charlotte Baglioni | CC0 |
| [shrub_01](https://polyhaven.com/a/shrub_01) | Poly Haven | plant | Rico Cilliers | CC0 |
| [shrub_02](https://polyhaven.com/a/shrub_02) | Poly Haven | plant | Rico Cilliers | CC0 |
| [shrub_04](https://polyhaven.com/a/shrub_04) | Poly Haven | plant | Rico Cilliers | CC0 |
| [snow_02](https://polyhaven.com/a/snow_02) | Poly Haven | snow | Rob Tuytel | CC0 |
| [tree_bark_03](https://polyhaven.com/a/tree_bark_03) | Poly Haven | bark | Rob Tuytel | CC0 |
| [tree_small_02](https://polyhaven.com/a/tree_small_02) | Poly Haven | plant | Rico Cilliers | CC0 |
| [trident_maple_bark](https://polyhaven.com/a/trident_maple_bark) | Poly Haven | bark | Charlotte Baglioni | CC0 |
| [wood_0027](https://www.texturecan.com/details/221/) | TextureCan | bark | TextureCan | CC0 |

<!-- ASSETS:END -->

## Tools

Plain Python 3.10+, standard library only, in `tools/`. Run them from this folder, by hand.

| Tool | Purpose |
| --- | --- |
| `mirror_sync.py` | The one command: build the new archives, verify them, upload them, verify them online, and only then commit and push `mirror.json` and `README.md`, then copy the index into the add-on. Dry run by default; `--go` does it; `--no-push` commits without pushing. Stops at the first failure; run it again to resume. |
| `mirror_build.py` | Collects the assets (pack manifests of the add-on + `sources.json`) and builds the archives and `mirror.json`. `--dry-run` prints the expected sizes without downloading; `--res 2k,4k` and `--only <asset_id>` restrict the run; `--refresh` downloads again to find changes at the sources; `--refresh-barks` refetches the Poly Haven bark list; `--readme` regenerates the table above; `--bundle` copies `mirror.json` into the add-on. |
| `mirror_verify.py` | Checks every local archive against `mirror.json` (size, SHA-256, zip integrity). `--remote` downloads each archive from its release and checks it. |
| `mirror_upload.py` | Uploads the archives that are missing from the releases (GitHub REST API, token from `gh auth token`, never printed). Dry run by default, `--go` uploads. Never replaces an existing asset. |
| `backup_library.py` | Copies a library folder into `library/` (robocopy `/MIR` on Windows) and writes `library_SHA256SUMS.txt`; `--check` verifies the copy. |
| `mirror_net.py` | Transfer engine of the tools: resumable downloads, shared throttle, delay based rate control. |

Transfers are polite by default: the rate adapts to the delay on your network (a transfer never builds a queue
above about 25 ms), runs at below normal CPU priority and uses 4 parallel transfers (`--jobs`). `--full` turns
the adaptation off, `--max-rate MB/s` sets a fixed cap. Requests identify the software with the
User-Agent `LCT-TreeLibrary-Mirror/1.0 (LudiCrows Tech)`; the Poly Haven data is read through its public API only,
with at most 2 concurrent API requests.

Publish:

```
python tools/mirror_sync.py              # dry run: sizes, what is new, what would be uploaded
python tools/mirror_sync.py --go
```

`archives/`, `library/` and `library_SHA256SUMS.txt` are local only (see `.gitignore`).

## License

The assets are CC0 1.0. Tools: GPL-3.0-or-later. Author: LudiCrows Tech.
