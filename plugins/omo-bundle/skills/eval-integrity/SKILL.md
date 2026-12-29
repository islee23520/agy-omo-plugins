---
name: eval-integrity
description: "Audits the scientific and engineering integrity of an evaluation, benchmark, metric, A/B test, holdout split, LLM-judge setup, or performance claim. Use whenever deciding whether a measurement, comparison, or claimed improvement is independent, uncontaminated, and trustworthy."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# Evaluation Integrity Audit

Use this checklist whenever designing, reviewing, or challenging a benchmark, eval harness, A/B comparison, LLM-as-a-judge score, or "X is better/faster than Y" claim.

## Core Principle
An evaluation is trustworthy only if the system under test **cannot game the grading signal**, **comparisons are apples-to-apples**, and **variance is measured rather than hidden**.

## Seven Integrity Dimensions

### 1. Holdout & Leakage Prevention
- Are training, prompt-tuning, few-shot exemplars, and test splits strictly disjoint?
- Check for exact duplicates, near-duplicates, temporal leakage (future data predicting past), entity leakage (same user/repo/file in both splits), and indirect leakage via error-analysis overfitting to the test set.
- Verify no ground-truth labels, test assertions, or hidden grading fixtures are visible to the model or agent during execution.

### 2. Ground Truth & Oracle Validity
- Does the grading oracle actually measure the claimed capability, or only a fragile proxy (e.g., regex match, line count, mock call count)?
- Audit a random sample of pass and fail cases by hand to estimate false-positive and false-negative rates of the grader itself.
- For code benchmarks, confirm tests execute real behavior in a clean isolated environment rather than reusing mutated state from prior runs.

### 3. Apples-to-Apples Baselines
- Do baseline and treatment share the same dataset version, hardware, timeouts, retry budgets, token/compute limits, tool access, and prompt hygiene?
- Flag unfair handicaps: weaker baseline model/config, uncalibrated thresholds, cherry-picked subsets, or asymmetric caching (warm cache vs. cold start).

### 4. Statistical Power & Variance
- Report sample size (`n`), dispersion (std/IQR or bootstrap confidence intervals), and multi-seed / multi-trial variance — never a single lucky run.
- Check for multiple-comparisons bias (running 20 variants and reporting only the winner without holdout confirmation) and survivorship bias (dropping timeouts/errors from the denominator).
- Denominators must include failed, timed-out, and refused trials explicitly.

### 5. LLM-as-a-Judge Hygiene (When Applicable)
- Guard against position bias (randomize A/B order), verbosity bias (longer answers scoring higher), and self-preference bias (same model family judging its own outputs).
- Use explicit anchored rubrics with concrete fail conditions; calibrate judge agreement against a human-labeled subset (`Cohen's kappa` / precision-recall).

### 6. Metric Gaming & Goodhart Checks
- Ask: *"What is the laziest trivial policy that maximizes this metric without solving the task?"*
- Check that no shortcut (hardcoded outputs, skipping slow checks, suppressing errors, relaxing tolerances) explains the reported gain.

### 7. Reproducibility & Audit Trail
- Are exact commit SHAs, dataset hashes, seeds, commands, and raw per-item outputs preserved so an independent reviewer can rerun and obtain the same numbers?

## Verdict Format

Conclude every audit with a clear verdict:
- **TRUSTWORTHY**: Controls hold; cite observed evidence and residual limitations.
- **CONFOUNDED / NEEDS RE-RUN**: List exact threats to validity, ranked by severity, and the minimal experimental fix required to make the claim valid.
- **INVALID**: Explain the fatal leakage, broken oracle, or denominator error with concrete examples.
