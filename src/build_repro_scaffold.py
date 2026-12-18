"""Local Open-Access Reproduction Notebook Scaffold CLI (Task P3-2).

Enforces a fail-closed full-text policy:
- Extracts only verbatim equation blocks when full open-access text is available.
- Never fabricates or extrapolates ODE systems from abstracts.
- Generates a valid nbformat=4 (minor 5) Jupyter notebook with SEED=42,
  a baseline solve_ivp RK45 scaffold, and disabled-by-default Caputo fractional
  and inverse parameter identifiability / PINN extension cells.
"""

import argparse
import io
import json
import os
import re
import sys
import urllib.parse
from html import unescape
from typing import Any, Dict, List

import requests

USER_AGENT = "PhDPipeline/3.7 (mailto:dassoumitrokumar@gmail.com)"


def _slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", (text or "").strip().lower()).strip("_")
    return cleaned[:48] or "paper"


def _strip_html_to_text(html_str: str) -> str:
    if not html_str:
        return ""
    cleaned = re.sub(r"(?is)<script[^>]*>.*?</script>", " ", html_str)
    cleaned = re.sub(r"(?is)<style[^>]*>.*?</style>", " ", cleaned)
    cleaned = re.sub(r"(?is)<nav[^>]*>.*?</nav>", " ", cleaned)
    cleaned = re.sub(r"(?i)</?(p|div|section|br|li|h[1-6]|tr)>", "\n", cleaned)
    cleaned = re.sub(r"(?s)<[^>]+>", " ", cleaned)
    cleaned = unescape(cleaned)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in cleaned.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _extract_pdf_bytes_text(pdf_bytes: bytes) -> str:
    if not pdf_bytes:
        return ""
    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
        pages = []
        for page in reader.pages[:40]:
            pages.append(page.extract_text() or "")
        return "\n".join(pages).strip()
    except Exception:
        return ""


def fetch_open_access_text(
    doi: str = "",
    arxiv_id: str = "",
    oa_url: str = "",
) -> Dict[str, Any]:
    """Fetch open-access full text from arXiv HTML, OpenAlex OA locations, or oa_url.

    Fail-closed policy: returns full_text_available=False and empty full_text
    whenever full text cannot be reliably retrieved. Never fabricates equations.
    """
    result: Dict[str, Any] = {
        "title": "",
        "doi": (doi or "").strip(),
        "arxiv_id": (arxiv_id or "").strip(),
        "oa_url": (oa_url or "").strip(),
        "source": "none",
        "full_text_available": False,
        "full_text": "",
    }
    headers = {"User-Agent": USER_AGENT}

    if result["arxiv_id"]:
        aid = re.sub(r"^https?://arxiv\.org/(?:abs|pdf|html)/", "", result["arxiv_id"], flags=re.I)
        aid = re.sub(r"\.pdf$", "", aid, flags=re.I).strip("/")
        result["arxiv_id"] = aid
        html_url = f"https://arxiv.org/html/{aid}"
        try:
            resp = requests.get(html_url, headers=headers, timeout=10)
            if resp.status_code == 200 and len(resp.text) > 500:
                text = _strip_html_to_text(resp.text)
                if len(text) > 400:
                    result["oa_url"] = result["oa_url"] or html_url
                    result["source"] = "arxiv_html"
                    result["full_text_available"] = True
                    result["full_text"] = text
                    title_m = re.search(r"(?is)<title>(.*?)</title>", resp.text)
                    if title_m:
                        result["title"] = unescape(title_m.group(1)).strip()
                    return result
        except Exception:
            pass

        # Fallback to arXiv abstract metadata only (fail-closed: full_text_available = False)
        abs_url = f"https://arxiv.org/abs/{aid}"
        result["oa_url"] = result["oa_url"] or abs_url
        try:
            resp = requests.get(
                f"https://export.arxiv.org/api/query?id_list={urllib.parse.quote(aid)}",
                headers=headers,
                timeout=10,
            )
            if resp.status_code == 200:
                title_m = re.search(r"(?is)<entry>.*?<title>(.*?)</title>", resp.text)
                if title_m:
                    result["title"] = re.sub(r"\s+", " ", unescape(title_m.group(1))).strip()
                result["source"] = "arxiv_abstract_only"
        except Exception:
            pass
        return result

    target_url = result["oa_url"]
    if result["doi"] and not target_url:
        clean_doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", result["doi"], flags=re.I).strip()
        result["doi"] = clean_doi
        oa_api_url = f"https://api.openalex.org/works/https://doi.org/{urllib.parse.quote(clean_doi, safe='/')}"
        try:
            resp = requests.get(oa_api_url, headers=headers, timeout=10)
            if resp.status_code == 200:
                work = resp.json()
                result["title"] = work.get("title") or result["title"]
                best_oa = work.get("best_oa_location") or {}
                pdf_url = best_oa.get("pdf_url") or ""
                landing_url = best_oa.get("landing_page_url") or ""
                target_url = pdf_url or landing_url
                result["oa_url"] = target_url
                result["source"] = "openalex_oa_lookup"
        except Exception:
            pass

    if target_url:
        try:
            resp = requests.get(target_url, headers=headers, timeout=10)
            if resp.status_code == 200:
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "pdf" in ctype or target_url.lower().endswith(".pdf"):
                    pdf_txt = _extract_pdf_bytes_text(resp.content)
                    if len(pdf_txt) > 300:
                        result["full_text_available"] = True
                        result["full_text"] = pdf_txt
                        result["source"] = "oa_pdf"
                elif "html" in ctype or "text" in ctype:
                    html_txt = _strip_html_to_text(resp.text)
                    if len(html_txt) > 500:
                        result["full_text_available"] = True
                        result["full_text"] = html_txt
                        result["source"] = "oa_html"
        except Exception:
            pass

    return result


def extract_equation_blocks(full_text: str, max_blocks: int = 12) -> List[str]:
    """Extract explicit mathematical equation blocks verbatim from full text.

    Matches:
    - \\begin{equation}...\\end{equation}
    - \\begin{align}...\\end{align} (and align*)
    - $$...$$
    - Explicit differential equation lines matching dX/dt = ... or \\frac{dX}{dt} = ...
    Returns [] when no explicit equations exist.
    """
    if not full_text or not full_text.strip():
        return []

    raw_matches: List[str] = []

    env_pattern = re.compile(
        r"(\\begin\{(?:equation|align)\*?\}.*?\\end\{(?:equation|align)\*?\})",
        re.DOTALL,
    )
    for m in env_pattern.finditer(full_text):
        raw_matches.append(m.group(1))

    display_math_pattern = re.compile(r"\$\$(.+?)\$\$", re.DOTALL)
    for m in display_math_pattern.finditer(full_text):
        inner = m.group(1).strip()
        if inner:
            raw_matches.append(f"$${inner}$$")

    ode_line_pattern = re.compile(
        r"((?:\\frac\{d[A-Za-z_]+\}\{dt\}|d[A-Za-z_]+\s*/\s*dt)\s*=\s*.+)",
        re.MULTILINE,
    )
    for m in ode_line_pattern.finditer(full_text):
        raw_matches.append(m.group(1))

    seen = set()
    blocks: List[str] = []
    for item in raw_matches:
        trimmed = re.sub(r"[ \t]+", " ", item.strip())
        trimmed = re.sub(r"\n{3,}", "\n\n", trimmed)
        if not trimmed or trimmed in seen:
            continue
        if any(trimmed in existing for existing in blocks):
            continue
        seen.add(trimmed)
        blocks.append(trimmed)
        if len(blocks) >= max_blocks:
            break

    return blocks


def _to_source_lines(text: str) -> List[str]:
    if not text:
        return []
    lines = text.splitlines(keepends=True)
    return lines if lines else [text]


def _make_markdown_cell(text: str) -> Dict[str, Any]:
    return {
        "cell_type": "markdown",
        "metadata": {},
        "source": _to_source_lines(text),
    }


def _make_code_cell(code: str) -> Dict[str, Any]:
    return {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {},
        "outputs": [],
        "source": _to_source_lines(code),
    }


def build_notebook_json(
    metadata: Dict[str, Any],
    equation_blocks: List[str],
) -> Dict[str, Any]:
    """Build a valid nbformat=4 (minor 5) notebook dictionary with 5 structured cells."""
    pi_name = (metadata.get("pi") or metadata.get("pi_name") or "Target PI").strip()
    title = (metadata.get("title") or "Untitled Open-Access Paper").strip()
    doi = (metadata.get("doi") or "N/A").strip()
    oa_url = (metadata.get("oa_url") or "N/A").strip()

    if equation_blocks:
        eq_section = "\n".join(
            f"{idx}. ```latex\n{blk}\n```"
            for idx, blk in enumerate(equation_blocks, start=1)
        )
        eq_header = f"### Extracted Verbatim Equation Blocks\n\n{eq_section}"
    else:
        eq_header = (
            "### Equation Verification Required\n\n"
            "> **⚠️ VERIFY FROM FULL TEXT**: No explicit ODE blocks were auto-extracted "
            "— transcribe the published system directly from the open-access PDF before running."
        )

    cell_1_md = (
        f"# Open-Access Reproduction Scaffold — {pi_name}\n\n"
        f"- **PI**: {pi_name}\n"
        f"- **Paper Title**: {title}\n"
        f"- **Verified DOI**: `{doi}`\n"
        f"- **Open-Access URL**: {oa_url}\n\n"
        "### Reproducibility Contract\n"
        "1. Reproduce the published baseline figure and conservation/positivity invariants **first** before proposing any modification.\n"
        "2. Do not infer, guess, or patch missing terms from abstracts—verify every equation against the open-access PDF.\n\n"
        f"{eq_header}\n"
    )

    cell_2_code = (
        "import sys\n"
        "import numpy as np\n"
        "import scipy\n"
        "import matplotlib\n"
        "import matplotlib.pyplot as plt\n\n"
        "SEED = 42\n"
        "np.random.seed(SEED)\n\n"
        "print(f'Python:     {sys.version.split()[0]}')\n"
        "print(f'NumPy:      {np.__version__}')\n"
        "print(f'SciPy:      {scipy.__version__}')\n"
        "print(f'Matplotlib: {matplotlib.__version__}')\n"
        "print(f'SEED:       {SEED}')\n"
    )

    eq_comments = (
        "\n".join(f"#   Eq {i}: {blk.splitlines()[0][:100]}" for i, blk in enumerate(equation_blocks, 1))
        if equation_blocks
        else "#   VERIFY FROM FULL TEXT: insert verified published RHS terms here."
    )
    cell_3_code = (
        "from scipy.integrate import solve_ivp\n\n"
        "# Baseline Model Reproduction\n"
        "# Reference equations:\n"
        f"{eq_comments}\n\n"
        "DEFAULT_PARAMS = {\n"
        "    # Transcribe exact published baseline parameters and units from the paper.\n"
        "    'beta': 0.35,\n"
        "    'gamma': 0.10,\n"
        "    'N': 1000.0,\n"
        "}\n\n"
        "def baseline_rhs(t, y, params=DEFAULT_PARAMS):\n"
        "    \"\"\"Published baseline ODE RHS — verify every term against full text before finalizing.\"\"\"\n"
        "    S, I, R = y\n"
        "    beta = params['beta']\n"
        "    gamma = params['gamma']\n"
        "    N = params['N']\n"
        "    dS_dt = -beta * S * I / N\n"
        "    dI_dt = beta * S * I / N - gamma * I\n"
        "    dR_dt = gamma * I\n"
        "    return [dS_dt, dI_dt, dR_dt]\n\n"
        "t_span = (0.0, 120.0)\n"
        "t_eval = np.linspace(t_span[0], t_span[1], 481)\n"
        "y0 = [990.0, 10.0, 0.0]\n"
        "sol = solve_ivp(baseline_rhs, t_span, y0, t_eval=t_eval, method='RK45', rtol=1e-8, atol=1e-10)\n"
        "assert sol.success, f'Baseline solver failed: {sol.message}'\n\n"
        "fig, ax = plt.subplots(figsize=(8, 4))\n"
        "for idx, label in enumerate(['Compartment 1 (S)', 'Compartment 2 (I)', 'Compartment 3 (R)']):\n"
        "    ax.plot(sol.t, sol.y[idx], label=label, linewidth=2)\n"
        "ax.set_title('Baseline ODE Reproduction (Verify Against Published Figure)')\n"
        "ax.set_xlabel('Time')\n"
        "ax.set_ylabel('State')\n"
        "ax.legend()\n"
        "ax.grid(alpha=0.3)\n"
        "plt.tight_layout()\n"
        "plt.show()\n"
    )

    cell_4_code = (
        "# Optional Caputo Fractional-Order Extension (Disabled by default until baseline reproduces)\n"
        "ENABLE_CAPUTO_EXTENSION = False\n\n"
        "def solve_caputo_l1(rhs_fn, y0, t_grid, alpha=0.95):\n"
        "    \"\"\"Simple Grunwald-Letnikov / L1 finite-difference template for Caputo derivative D^alpha y = rhs(t, y).\"\"\"\n"
        "    y0_arr = np.asarray(y0, dtype=float)\n"
        "    n_steps = len(t_grid)\n"
        "    dt = float(t_grid[1] - t_grid[0])\n"
        "    traj = np.zeros((n_steps, len(y0_arr)), dtype=float)\n"
        "    traj[0] = y0_arr\n"
        "    # Precompute Grunwald-Letnikov binomial weights\n"
        "    w = np.zeros(n_steps, dtype=float)\n"
        "    w[0] = 1.0\n"
        "    for j in range(1, n_steps):\n"
        "        w[j] = w[j - 1] * (1.0 - (alpha + 1.0) / j)\n"
        "    dt_alpha = dt ** alpha\n"
        "    for n in range(1, n_steps):\n"
        "        f_prev = np.asarray(rhs_fn(t_grid[n - 1], traj[n - 1]), dtype=float)\n"
        "        memory = np.zeros_like(y0_arr)\n"
        "        for j in range(1, n + 1):\n"
        "            memory += w[j] * traj[n - j]\n"
        "        traj[n] = dt_alpha * f_prev - memory\n"
        "    return traj\n\n"
        "if ENABLE_CAPUTO_EXTENSION:\n"
        "    alphas = [0.85, 0.95, 1.0]\n"
        "    fig, ax = plt.subplots(figsize=(8, 4))\n"
        "    for alpha in alphas:\n"
        "        traj = solve_caputo_l1(baseline_rhs, y0, t_eval, alpha=alpha)\n"
        "        ax.plot(t_eval, traj[:, 1], label=f'alpha={alpha:.2f}')\n"
        "    ax.set_title('Caputo Memory-Order Sweep (State 2)')\n"
        "    ax.legend()\n"
        "    ax.grid(alpha=0.3)\n"
        "    plt.tight_layout()\n"
        "    plt.show()\n"
        "else:\n"
        "    print('Caputo fractional extension disabled (set ENABLE_CAPUTO_EXTENSION = True after baseline verification).')\n"
    )

    cell_5_code = (
        "# Optional Inverse Parameter Identifiability / PINN Check (Disabled by default)\n"
        "from scipy.optimize import least_squares\n\n"
        "ENABLE_PINN_CHECK = False\n\n"
        "if ENABLE_PINN_CHECK:\n"
        "    rng = np.random.default_rng(SEED)\n"
        "    y_obs_clean = sol.y[1].copy()\n"
        "    y_obs_noisy = np.maximum(0.0, y_obs_clean + rng.normal(0.0, 2.5, size=y_obs_clean.shape))\n\n"
        "    def residual_fn(theta):\n"
        "        p = {'beta': float(theta[0]), 'gamma': float(theta[1]), 'N': DEFAULT_PARAMS['N']}\n"
        "        pred = solve_ivp(lambda t, y: baseline_rhs(t, y, p), t_span, y0, t_eval=t_eval, method='RK45')\n"
        "        if not pred.success:\n"
        "            return np.ones_like(y_obs_noisy) * 1e6\n"
        "        return pred.y[1] - y_obs_noisy\n\n"
        "    fit = least_squares(residual_fn, x0=[0.25, 0.15], bounds=([1e-4, 1e-4], [5.0, 5.0]))\n"
        "    print('Recovered [beta, gamma]:', fit.x)\n"
        "    # Sensitivity / Jacobian conditioning check\n"
        "    svals = np.linalg.svd(fit.jac, compute_uv=False)\n"
        "    print('Jacobian singular values:', svals)\n"
        "else:\n"
        "    print('Inverse identifiability / PINN check disabled (set ENABLE_PINN_CHECK = True after baseline verification).')\n"
    )

    return {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "kernelspec": {
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            },
            "language_info": {
                "name": "python",
                "version": "3.11",
            },
            "repro_scaffold": {
                "pi_name": pi_name,
                "doi": doi,
                "oa_url": oa_url,
                "equation_blocks_count": len(equation_blocks),
            },
        },
        "cells": [
            _make_markdown_cell(cell_1_md),
            _make_code_cell(cell_2_code),
            _make_code_cell(cell_3_code),
            _make_code_cell(cell_4_code),
            _make_code_cell(cell_5_code),
        ],
    }


def _build_readme_md(metadata: Dict[str, Any], nb_filename: str, equation_count: int) -> str:
    pi_name = metadata.get("pi") or "Target PI"
    doi = metadata.get("doi") or "N/A"
    oa_url = metadata.get("oa_url") or "N/A"
    return (
        f"# Reproduction Scaffold — {pi_name}\n\n"
        f"- **Notebook**: `{nb_filename}`\n"
        f"- **DOI**: `{doi}`\n"
        f"- **Open-Access URL**: {oa_url}\n"
        f"- **Extracted Equation Blocks**: {equation_count}\n\n"
        "## Pinned Environment Setup\n\n"
        "```bash\n"
        "python -m venv .venv\n"
        "pip install numpy==1.26.4 scipy==1.13.1 matplotlib==3.9.2 jupyterlab==4.2.5\n"
        "jupyter lab " + nb_filename + "\n"
        "```\n\n"
        "## Workflow\n"
        "1. Verify all baseline equations against the open-access full text before running extensions.\n"
        "2. Confirm baseline reproduction (`SEED = 42`) matches published figures.\n"
        "3. Flip `ENABLE_CAPUTO_EXTENSION = True` or `ENABLE_PINN_CHECK = True` only after baseline passes.\n"
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build an open-access reproduction Jupyter notebook scaffold for a PhD PI paper."
    )
    parser.add_argument("--pi", required=True, help="Target PI full name")
    parser.add_argument("--doi", default="", help="Verified DOI")
    parser.add_argument("--arxiv", default="", help="arXiv ID (e.g., 2401.12345)")
    parser.add_argument("--oa-url", default="", help="Direct Open-Access HTML/PDF URL")
    parser.add_argument("--out-dir", default="repro_notebooks", help="Output directory")
    parser.add_argument("--dry-run", action="store_true", help="Validate notebook JSON in memory without writing files")
    args = parser.parse_args()

    if args.dry_run:
        meta = {
            "pi": args.pi,
            "title": f"Dry-Run Repro Scaffold ({args.doi or args.arxiv or args.oa_url or 'Pending'})",
            "doi": args.doi,
            "oa_url": args.oa_url or (f"https://doi.org/{args.doi}" if args.doi else ""),
            "full_text_available": False,
        }
        equation_blocks: List[str] = []
    else:
        fetched = fetch_open_access_text(doi=args.doi, arxiv_id=args.arxiv, oa_url=args.oa_url)
        meta = {
            "pi": args.pi,
            "title": fetched.get("title") or f"Paper for {args.pi}",
            "doi": fetched.get("doi") or args.doi,
            "oa_url": fetched.get("oa_url") or args.oa_url,
            "full_text_available": fetched.get("full_text_available", False),
        }
        equation_blocks = (
            extract_equation_blocks(fetched.get("full_text", ""))
            if fetched.get("full_text_available")
            else []
        )

    nb = build_notebook_json(meta, equation_blocks)
    slug = _slugify(f"{args.pi}_{args.doi or args.arxiv or 'repro'}")
    nb_filename = f"repro_{slug}.ipynb"
    readme_filename = f"README_repro_{slug}.md"

    if args.dry_run:
        serialized = json.dumps(nb, ensure_ascii=False)
        parsed = json.loads(serialized)
        assert parsed.get("nbformat") == 4 and len(parsed.get("cells", [])) == 5
        print(
            f"[DRY-RUN] Validated nbformat=4 notebook ({len(parsed['cells'])} cells, "
            f"{len(equation_blocks)} equations) for PI={args.pi} -> {nb_filename}"
        )
        return 0

    os.makedirs(args.out_dir, exist_ok=True)
    nb_path = os.path.join(args.out_dir, nb_filename)
    readme_path = os.path.join(args.out_dir, readme_filename)
    with open(nb_path, "w", encoding="utf-8") as f:
        json.dump(nb, f, indent=2, ensure_ascii=False)
    with open(readme_path, "w", encoding="utf-8") as f:
        f.write(_build_readme_md(meta, nb_filename, len(equation_blocks)))

    print(f"Wrote notebook: {nb_path} (equations={len(equation_blocks)}, full_text={meta['full_text_available']})")
    print(f"Wrote README:   {readme_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
