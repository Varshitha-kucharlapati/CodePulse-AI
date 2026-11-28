# Software failure datasets

This module builds separate point-in-time datasets for CI failure prediction, defect-pair prediction, and test recommendation. The pipeline uses Python 3.12's standard library. Controlled pytest capture also requires the tested project's locked environment.

- [Dataset guide and evaluation protocol](../docs/datasets.md)
- [Data dictionary](data-dictionary.md)
- [Reference dataset and split files](reference/)
- [Generated exploratory analysis](reference/analysis.md)

From the repository root on Linux:

```sh
export PYTHONPATH="$PWD/data-processing"
python3.12 -m codepulse_dataset fetch
python3.12 -m codepulse_dataset build --output .dataset-work/rebuild
```

From the repository root on Windows 11 PowerShell:

```powershell
$env:PYTHONPATH = Join-Path $PWD 'data-processing'
py -3.12 -m codepulse_dataset fetch
py -3.12 -m codepulse_dataset build --output .dataset-work/rebuild
```

The fetch step downloads approximately 461 MB of checksum-pinned source archives to `.dataset-work/raw`. The build combines them with the frozen [reference inputs](reference-inputs/) and writes a manifest of every input and output hash. Compare output hashes against the checked-in reference manifest. Run `python -m codepulse_dataset verify --output data-processing/reference` to check the published files without the raw archives. The raw archives and temporary workspaces are ignored by Git.

Use `python -m codepulse_dataset --help` for the API snapshot, commit-evidence, and controlled pytest commands.
