"""
Helpers for SF-Tractor (study type SF-GWAS-TRACTOR): Tractor's local-ancestry-aware
association test for two-way admixed cohorts, which sfkit runs with the SF-GWAS runner
and sfgwas's "tractor" protocol (config/tractor, PROTOCOL=tractor).

Besides the SF-GWAS inputs, each data party registers three Tractor streams per genotype
block (block b is chromosome b + 1, i.e. line b + 1 of chrom_sizes.txt), at fixed paths
under its registered data path:

    <data_path>/tractor/anc0.hapcount.<b>.bin   haplotypes of ancestry 0 (0..2)
    <data_path>/tractor/anc0.dosage.<b>.bin     alternate alleles on ancestry-0 haplotypes
    <data_path>/tractor/anc1.dosage.<b>.bin     alternate alleles on ancestry-1 haplotypes

Each is a row-major int8 matrix of NUM_INDS samples by the block's SNPs (negative =
missing), in the main genotypes' sample and SNP order. Participants write them from the
output of Tractor's extract_tracts.py with sfgwas's scripts/convert_tractor_to_blocks.py.
The two ancestry labels (tractor_ancestry_labels) only name the result columns: the first
is ancestry 0, the second ancestry 1.
"""

import math
import os
import re
from contextlib import nullcontext
from itertools import zip_longest
from typing import Iterator, List, Optional, Tuple

import tomlkit

from sfkit.utils import constants
from sfkit.utils.helper_functions import condition_or_fail

TRACTOR_DIR = "tractor"
# sfgwas config key -> file stem of <data_path>/tractor/<stem>.<block>.bin
TRACTOR_STREAMS = {
    "tractor_geno_prefix_a": "anc0.hapcount",
    "tractor_geno_prefix_amr": "anc0.dosage",
    "tractor_geno_prefix_eur": "anc1.dosage",
}
CONVERTER = "sfgwas/scripts/convert_tractor_to_blocks.py"

DEFAULT_LABELS = "AMR,EUR"
DEFAULT_COUNT_THRESHOLD = 20
DEFAULT_DET_TOL = 1e-6
# names the result columns when no labels are configured (demo mode), as Tractor does
FALLBACK_LABELS = ["anc0", "anc1"]
LABEL_PATTERN = re.compile(r"[A-Za-z0-9_]+")

RESULTS_FILENAME = "tractor_results.tsv"
SNP_INDEX_FILENAME = "tractor_snp_index.txt"
# columns of sfgwas's out/party<N>/tractor_<k>.txt, which has no header
NUM_RAW_COLUMNS = 10


def tractor_stream_prefixes(data_path: str) -> dict:
    """sfgwas config key -> file prefix of each Tractor stream under data_path"""
    return {key: os.path.join(data_path, TRACTOR_DIR, stem) for key, stem in TRACTOR_STREAMS.items()}


def tractor_stream_file(prefix: str, block: int) -> str:
    return f"{prefix}.{block}.bin"


def parse_tractor_labels(value) -> List[str]:
    labels = [str(label).strip() for label in value] if isinstance(value, list) else str(value).split(",")
    labels = [label.strip() for label in labels]
    if len(labels) != 2 or labels[0] == labels[1] or not all(LABEL_PATTERN.fullmatch(label) for label in labels):
        raise ValueError(
            "tractor_ancestry_labels must be two different names made of letters, digits or underscores, "
            f"separated by a comma (e.g. {DEFAULT_LABELS}); got {value!r}"
        )
    return labels


def parse_tractor_count_threshold(value) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = math.nan
    if not (number.is_integer() and number >= 0):
        raise ValueError(f"tractor_count_threshold must be a whole number of at least 0; got {value!r}")
    return int(number)


def parse_tractor_det_tol(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = math.nan
    if not (math.isfinite(number) and number >= 0):
        raise ValueError(f"tractor_det_tol must be a number of at least 0; got {value!r}")
    return number


def tractor_parameters(parameters: dict) -> Tuple[List[str], int, float]:
    """
    The study's Tractor parameters (labels, count threshold, det tolerance), with the
    website's defaults for any that are not set. Raises ValueError for invalid values.
    """

    def value(key: str, default):
        raw = parameters.get(key, {}).get("value", "")
        return default if raw == "" or raw is None else raw

    return (
        parse_tractor_labels(value("tractor_ancestry_labels", DEFAULT_LABELS)),
        parse_tractor_count_threshold(value("tractor_count_threshold", DEFAULT_COUNT_THRESHOLD)),
        parse_tractor_det_tol(value("tractor_det_tol", DEFAULT_DET_TOL)),
    )


def read_chrom_sizes(path: str) -> List[int]:
    """
    The SNP count of each genotype block, one line per block, read as strictly as sfgwas
    reads it (every line is a block; a blank line is an error). Raises ValueError.
    """
    sizes = []
    with open(path) as f:
        for line_number, line in enumerate(f, start=1):
            value = line.rstrip("\r\n")
            if not value.isdigit():
                raise ValueError(f"line {line_number} of {path} is not a number of SNPs: {value!r}")
            sizes.append(int(value))
    if not sizes:
        raise ValueError(f"{path} is empty")
    return sizes


def tractor_results_header(labels: List[str]) -> List[str]:
    """
    Tractor's own column names for the two-way model y ~ covariates + hapcount_anc0 +
    dosage_anc0 + dosage_anc1, with the labels in place of anc0 and anc1
    """
    first, second = labels
    return [
        "CHROM",
        "POS",
        "ID",
        "PHENO",
        f"LAeff_{first}",
        f"LAse_{first}",
        f"LApval_{first}",
        f"beta_{first}",
        f"se_{first}",
        f"pval_{first}",
        f"beta_{second}",
        f"se_{second}",
        f"pval_{second}",
        "valid",
    ]


def iter_tested_snps(index_file: str, snp_pos_file: str, snp_ids_file: Optional[str]) -> Iterator[Tuple[str, str, str]]:
    """
    Yield (CHROM, POS, ID) for each SNP in sfgwas's tractor_snp_index.txt, whose lines
    are 0-based line numbers of snp_pos.txt and snp_ids.txt, in increasing order. The ID
    is "." without snp_ids.txt. Streams through the files, as they can be large.
    """
    with open(index_file) as index, open(snp_pos_file) as positions, (
        open(snp_ids_file) if snp_ids_file else nullcontext()
    ) as ids:
        line_number = -1
        pos_line, id_line = "", "."
        for raw in index:
            if not raw.strip():
                continue
            target = int(raw)
            # line_number is the previous SNP's (or -1), as each SNP's line has been read
            condition_or_fail(target > line_number, f"{index_file} is not in increasing order at SNP {target}")
            while line_number < target:
                pos_line = positions.readline()
                id_line = ids.readline() if ids else "."
                condition_or_fail(
                    bool(pos_line) and bool(id_line),
                    f"{index_file} lists SNP {target}, but {snp_pos_file if not pos_line else snp_ids_file} "
                    f"has only {line_number + 1} lines",
                )
                line_number += 1
            chrom, pos = pos_line.split()[:2]
            yield chrom, pos, id_line.strip() or "."


def write_tractor_results(
    out_dir: str, labels: List[str], snp_pos_file: str, snp_ids_file: Optional[str], results_file: str
) -> int:
    """
    Combine sfgwas's Tractor output in out_dir (tractor_<k>.txt per phenotype k, and
    tractor_snp_index.txt) with the SNPs' positions and IDs into one TSV: one row per
    tested SNP and phenotype, phenotype by phenotype. PHENO is the phenotype's 0-based
    column in pheno.txt (k). The statistics are copied as sfgwas wrote them (NaN where
    not valid). Returns the number of rows written.
    """
    index_file = os.path.join(out_dir, SNP_INDEX_FILENAME)
    condition_or_fail(os.path.isfile(index_file), f"Could not find {index_file}")
    num_pheno = 0
    while os.path.isfile(os.path.join(out_dir, f"tractor_{num_pheno}.txt")):
        num_pheno += 1
    condition_or_fail(num_pheno > 0, f"Could not find the Tractor results (tractor_0.txt) in {out_dir}")

    rows = 0
    partial_file = f"{results_file}.partial"
    with open(partial_file, "w") as out:
        out.write("\t".join(tractor_results_header(labels)) + "\n")
        for pheno in range(num_pheno):
            stats_file = os.path.join(out_dir, f"tractor_{pheno}.txt")
            with open(stats_file) as stats:
                snps = iter_tested_snps(index_file, snp_pos_file, snp_ids_file)
                for snp, line in zip_longest(snps, stats):
                    condition_or_fail(
                        snp is not None and line is not None,
                        f"{stats_file} and {index_file} list different numbers of SNPs",
                    )
                    fields = line.rstrip("\n").split("\t")
                    condition_or_fail(
                        len(fields) == NUM_RAW_COLUMNS,
                        f"{stats_file} has a line with {len(fields)} columns instead of {NUM_RAW_COLUMNS}",
                    )
                    out.write("\t".join([*snp, str(pheno), *fields]) + "\n")
                    rows += 1
    os.replace(partial_file, results_file)
    return rows


def read_toml(path: str) -> dict:
    with open(path) as f:
        return tomlkit.parse(f.read()).unwrap()


def make_tractor_results(role: str) -> str:
    """
    Write out/party<role>/tractor_results.tsv from this party's sfgwas Tractor output,
    taking the labels from the configGlobal.toml that sfkit wrote and the SNP files from
    the configLocal.Party<role>.toml that sfgwas ran with. Returns the file's path.
    """
    sfgwas_dir = f"{constants.EXECUTABLES_PREFIX}sfgwas"
    config_dir = os.path.join(sfgwas_dir, "config", "tractor")
    global_config = read_toml(os.path.join(config_dir, "configGlobal.toml"))
    local_config = read_toml(os.path.join(config_dir, f"configLocal.Party{role}.toml"))

    try:
        labels = parse_tractor_labels(global_config["tractor_ancestry_labels"])
    except (KeyError, ValueError):
        print(f"No tractor_ancestry_labels in the config; naming the ancestries {' and '.join(FALLBACK_LABELS)}")
        labels = FALLBACK_LABELS

    # sfgwas runs in its own directory, so relative paths in its config are relative to it
    snp_pos_file = os.path.join(sfgwas_dir, local_config["snp_position_file"])
    snp_ids_file = local_config.get("snp_ids_file")
    if snp_ids_file:
        snp_ids_file = os.path.join(sfgwas_dir, snp_ids_file)
    if not (snp_ids_file and os.path.isfile(snp_ids_file)):
        print("No snp_ids.txt; the SNPs' IDs are given as '.'")
        snp_ids_file = None

    out_dir = os.path.join(sfgwas_dir, "out", f"party{role}")
    results_file = os.path.join(out_dir, RESULTS_FILENAME)
    rows = write_tractor_results(out_dir, labels, snp_pos_file, snp_ids_file, results_file)
    print(f"Wrote {rows} Tractor results to {results_file}")
    return results_file
