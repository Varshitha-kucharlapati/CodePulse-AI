# Experimental code embeddings

The experiment adds frozen CodeBERTa representations to the existing point-in-time CI features. CodeBERTa is a six-layer RoBERTa-style model pretrained on code from CodeSearchNet. CodePulse pins the upstream revision and checksums for the tokenizer, configuration, and weights. The encoder runs locally with remote code disabled. The Git diffs are read as text and are neither executed nor sent to a hosted inference service. [CodeBERTa model card](https://huggingface.co/huggingface/CodeBERTa-small-v1)

## Reproduce the CPU experiment

Use a separate Python 3.12 environment. Install the existing pinned backend dependencies, the official CPU PyTorch wheel, and the experiment dependencies.

```sh
python -m pip install -r backend/requirements.txt
python -m pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r machine-learning/deep-requirements.txt
```

Set `PYTHONPATH` to the repository’s `machine-learning` directory. In PowerShell, use `$env:PYTHONPATH = Join-Path $PWD 'machine-learning'`. In a Linux shell, use `export PYTHONPATH="$PWD/machine-learning"`. Then run:

```sh
python -m codepulse_deep.fetch --checkpoint .dataset-work/deep/codeberta --repositories .dataset-work/deep/repos
python -m codepulse_deep --checkpoint .dataset-work/deep/codeberta --repositories .dataset-work/deep/repos --output .dataset-work/deep/rebuild
```

The mirrors contain public Git objects for the four reference GitHub Actions repositories. Results can differ in coverage if historical Git objects become inaccessible. The report records a SHA-256 digest of each retained stage's observation IDs. For optional GPU training, install the corresponding CUDA-capable PyTorch wheel and pass `--device cuda`. This runs frozen encoder inference and the fusion head's training on CUDA. The published results used the previous CPU environment. The current dependency pins include security updates.

## Comparison design

- The experiment reuses the published chronological and cross-repository assignments and validation stage cutoffs. It samples rows in fixed SHA-256 order inside each stage without using their labels. Source availability then determines the matched cohort. The reports separate missing diffs and unavailable historical objects from model results.
- Each input is the first-parent diff at the exact commit SHA in the CI record. Source files, CI workflow definitions, and explicit build manifests are eligible. Generated output, lockfiles, vendor code, and documentation are excluded. Only added and deleted text from at most eight sorted paths is kept. The encoder sees at most 128 tokens per diff.
- Mean pooled frozen embeddings are combined with the structured feature vector. Embedding scaling and PCA fit only on train, with at most 16 components used by the fusion head. The weighted two-layer head is trained on the training slice. Tuning, calibration, and threshold selection reuse their existing validation stages. A single-class calibration slice uses the identity mapping for all matched candidates.
- XGBoost and Logistic Regression are refitted on the same matched cohorts to isolate the contribution of embeddings. The experiment also recreates the existing full-fit baseline configurations and scores them on the same matched test rows. A matched plan with insufficient training, tuning, or selection classes produces an explicit unavailable result.
- Inference timing includes structured preprocessing and fresh tokenization and encoding for fusion. It excludes Git I/O and cold startup. The report records separate Git extraction, encoder load, embedding extraction, and head fit costs. Peak RSS is sampled for the experiment process and includes shared libraries. The model card's pretraining corpus may overlap public repositories, so this study does not establish repository novelty relative to pretraining.

The benefit gate requires an average-precision gain of 0.03 over the strongest structured comparison, Brier score within 0.005 of the best structured comparison, warmed p95 latency within 5× the fastest structured baseline, and encoder load RSS increase within 512 MiB on both plans. The runner writes reports and has no production integration hooks.

[Measured embedding evaluation](../machine-learning/deep-evaluation.md) · [Complete results and compute measurements](../machine-learning/deep-evaluation.json)
