from pathlib import Path

import pytest
import tomlkit

from sfkit.utils import tractor_helper_functions as tractor


def fail(condition: bool, message: str = "") -> None:
    if not condition:
        raise AssertionError(message)


@pytest.fixture(autouse=True)
def raise_on_failure(mocker):
    mocker.patch("sfkit.utils.tractor_helper_functions.condition_or_fail", fail)


def test_tractor_stream_prefixes():
    # the fixed place of the three streams under the registered data path, by sfgwas config key
    assert tractor.tractor_stream_prefixes("/data") == {
        "tractor_geno_prefix_a": "/data/tractor/anc0.hapcount",
        "tractor_geno_prefix_amr": "/data/tractor/anc0.dosage",
        "tractor_geno_prefix_eur": "/data/tractor/anc1.dosage",
    }
    assert tractor.tractor_stream_file("/data/tractor/anc0.dosage", 3) == "/data/tractor/anc0.dosage.3.bin"


def test_parse_tractor_labels():
    assert tractor.parse_tractor_labels("AMR,EUR") == ["AMR", "EUR"]
    assert tractor.parse_tractor_labels(" afr_1 , Eur ") == ["afr_1", "Eur"]
    assert tractor.parse_tractor_labels(["AFR", "EUR"]) == ["AFR", "EUR"]
    for labels in ["AMR", "AMR,EUR,AFR", "AMR,AMR", "AMR,", "AMR,EU R", "AMR,EUR-1", "", ["AMR"]]:
        with pytest.raises(ValueError, match="two different names"):
            tractor.parse_tractor_labels(labels)


def test_parse_tractor_count_threshold_and_det_tol():
    assert tractor.parse_tractor_count_threshold("20") == 20
    assert tractor.parse_tractor_count_threshold(20.0) == 20
    assert tractor.parse_tractor_count_threshold(0) == 0
    for value in ["-1", "2.5", "many", "", None, "nan"]:
        with pytest.raises(ValueError, match="tractor_count_threshold"):
            tractor.parse_tractor_count_threshold(value)

    assert tractor.parse_tractor_det_tol("1e-6") == 1e-6
    assert tractor.parse_tractor_det_tol(0) == 0.0
    for value in ["-1e-6", "inf", "nan", "tiny", None]:
        with pytest.raises(ValueError, match="tractor_det_tol"):
            tractor.parse_tractor_det_tol(value)


def test_tractor_parameters():
    parameters = {
        "tractor_ancestry_labels": {"value": "AFR,EUR"},
        "tractor_count_threshold": {"value": "10"},
        "tractor_det_tol": {"value": 1e-9},
    }
    assert tractor.tractor_parameters(parameters) == (["AFR", "EUR"], 10, 1e-9)
    # unset parameters take the website's defaults
    assert tractor.tractor_parameters({"tractor_det_tol": {"value": ""}}) == (["AMR", "EUR"], 20, 1e-6)
    parameters["tractor_ancestry_labels"]["value"] = "EUR,EUR"
    with pytest.raises(ValueError):
        tractor.tractor_parameters(parameters)


def test_read_chrom_sizes(tmp_path: Path):
    path = tmp_path / "chrom_sizes.txt"
    path.write_text("3\n0\r\n2\n")
    assert tractor.read_chrom_sizes(str(path)) == [3, 0, 2]
    path.write_text("3\nchr2 5\n")
    with pytest.raises(ValueError, match="line 2"):
        tractor.read_chrom_sizes(str(path))
    # sfgwas takes every line for a block, and fails on a blank one
    path.write_text("3\n0\n2\n\n")
    with pytest.raises(ValueError, match="line 4 of .* is not a number of SNPs: ''"):
        tractor.read_chrom_sizes(str(path))
    path.write_text("")
    with pytest.raises(ValueError, match="empty"):
        tractor.read_chrom_sizes(str(path))


def test_tractor_results_header():
    assert tractor.tractor_results_header(["AMR", "EUR"]) == (
        "CHROM POS ID PHENO LAeff_AMR LAse_AMR LApval_AMR beta_AMR se_AMR pval_AMR "
        "beta_EUR se_EUR pval_EUR valid"
    ).split()


def write_snps(directory: Path, num_snps: int, ids: bool = True) -> None:
    (directory / "snp_pos.txt").write_text("".join(f"{1 + j // 3}\t{1000 + j}\n" for j in range(num_snps)))
    if ids:
        (directory / "snp_ids.txt").write_text("".join(f"rs{j}\n" for j in range(num_snps)))


def raw_row(j: int, valid: bool = True) -> str:
    if not valid:
        return "\t".join(["NaN"] * 9 + ["false"]) + "\n"
    return "\t".join(f"{j}.{s}e-01" for s in range(9)) + "\ttrue\n"


def test_iter_tested_snps(tmp_path: Path):
    write_snps(tmp_path, 7)
    index = tmp_path / "tractor_snp_index.txt"
    index.write_text("0\n2\n3\n6\n")
    snps = list(tractor.iter_tested_snps(str(index), str(tmp_path / "snp_pos.txt"), str(tmp_path / "snp_ids.txt")))
    assert snps == [("1", "1000", "rs0"), ("1", "1002", "rs2"), ("2", "1003", "rs3"), ("3", "1006", "rs6")]

    # without snp_ids.txt (e.g. the demo fixture) the IDs are "."
    snps = list(tractor.iter_tested_snps(str(index), str(tmp_path / "snp_pos.txt"), None))
    assert [snp[2] for snp in snps] == ["."] * 4

    index.write_text("0\n7\n")
    with pytest.raises(AssertionError, match="lists SNP 7, but .*snp_pos.txt has only 7 lines"):
        list(tractor.iter_tested_snps(str(index), str(tmp_path / "snp_pos.txt"), None))
    index.write_text("2\n2\n")
    with pytest.raises(AssertionError, match="not in increasing order at SNP 2"):
        list(tractor.iter_tested_snps(str(index), str(tmp_path / "snp_pos.txt"), None))


def test_write_tractor_results(tmp_path: Path):
    write_snps(tmp_path, 6)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    # QC removed SNPs 1 and 4; SNP 5 is not valid for the second phenotype
    (out_dir / "tractor_snp_index.txt").write_text("0\n2\n3\n5\n")
    (out_dir / "tractor_0.txt").write_text("".join(raw_row(j) for j in (0, 2, 3, 5)))
    (out_dir / "tractor_1.txt").write_text("".join(raw_row(j, valid=j != 5) for j in (0, 2, 3, 5)))
    results = out_dir / "tractor_results.tsv"

    rows = tractor.write_tractor_results(
        str(out_dir), ["AFR", "EUR"], str(tmp_path / "snp_pos.txt"), str(tmp_path / "snp_ids.txt"), str(results)
    )

    assert rows == 8
    lines = [line.split("\t") for line in results.read_text().splitlines()]
    assert lines[0] == tractor.tractor_results_header(["AFR", "EUR"])
    assert [line[:4] for line in lines[1:]] == [
        ["1", "1000", "rs0", "0"],
        ["1", "1002", "rs2", "0"],
        ["2", "1003", "rs3", "0"],
        ["2", "1005", "rs5", "0"],
        ["1", "1000", "rs0", "1"],
        ["1", "1002", "rs2", "1"],
        ["2", "1003", "rs3", "1"],
        ["2", "1005", "rs5", "1"],
    ]
    # the statistics are copied as sfgwas wrote them
    assert "\t".join(lines[2][4:]) + "\n" == raw_row(2)
    assert lines[8][4:] == ["NaN"] * 9 + ["false"]
    # the raw outputs stay in place, and nothing is left half-written
    assert sorted(p.name for p in out_dir.iterdir()) == [
        "tractor_0.txt",
        "tractor_1.txt",
        "tractor_results.tsv",
        "tractor_snp_index.txt",
    ]

    # no SNP left to test: just the header
    for name in ("tractor_snp_index.txt", "tractor_0.txt", "tractor_1.txt"):
        (out_dir / name).write_text("")
    assert tractor.write_tractor_results(str(out_dir), ["A", "B"], str(tmp_path / "snp_pos.txt"), None, str(results)) == 0
    assert results.read_text().splitlines() == ["\t".join(tractor.tractor_results_header(["A", "B"]))]


def test_write_tractor_results_failures(tmp_path: Path):
    write_snps(tmp_path, 4)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    results = str(out_dir / "tractor_results.tsv")
    snp_pos = str(tmp_path / "snp_pos.txt")

    with pytest.raises(AssertionError, match="Could not find .*tractor_snp_index.txt"):
        tractor.write_tractor_results(str(out_dir), ["A", "B"], snp_pos, None, results)
    (out_dir / "tractor_snp_index.txt").write_text("0\n1\n")
    with pytest.raises(AssertionError, match="Could not find the Tractor results"):
        tractor.write_tractor_results(str(out_dir), ["A", "B"], snp_pos, None, results)

    (out_dir / "tractor_0.txt").write_text(raw_row(0))
    with pytest.raises(AssertionError, match="list different numbers of SNPs"):
        tractor.write_tractor_results(str(out_dir), ["A", "B"], snp_pos, None, results)
    (out_dir / "tractor_0.txt").write_text(raw_row(0) + raw_row(1) + raw_row(2))
    with pytest.raises(AssertionError, match="list different numbers of SNPs"):
        tractor.write_tractor_results(str(out_dir), ["A", "B"], snp_pos, None, results)
    (out_dir / "tractor_0.txt").write_text(raw_row(0) + "1\t2\ttrue\n")
    with pytest.raises(AssertionError, match="tractor_0.txt has a line with 3 columns instead of 10"):
        tractor.write_tractor_results(str(out_dir), ["A", "B"], snp_pos, None, results)


def test_make_tractor_results(mocker, tmp_path: Path):
    mocker.patch("sfkit.utils.tractor_helper_functions.constants.EXECUTABLES_PREFIX", f"{tmp_path}/")
    sfgwas_dir = tmp_path / "sfgwas"
    config_dir = sfgwas_dir / "config" / "tractor"
    config_dir.mkdir(parents=True)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    write_snps(data_dir, 3)
    out_dir = sfgwas_dir / "out" / "party2"
    out_dir.mkdir(parents=True)
    (out_dir / "tractor_snp_index.txt").write_text("1\n")
    (out_dir / "tractor_0.txt").write_text(raw_row(1))

    # the labels come from the configGlobal.toml sfkit wrote; the SNP files from the local config
    (config_dir / "configGlobal.toml").write_text(tomlkit.dumps({"tractor_ancestry_labels": ["AFR", "EUR"]}))
    (config_dir / "configLocal.Party2.toml").write_text(
        tomlkit.dumps(
            {
                "snp_position_file": str(data_dir / "snp_pos.txt"),
                "snp_ids_file": str(data_dir / "snp_ids.txt"),
                "output_dir": "out/party2",
            }
        )
    )
    path = tractor.make_tractor_results("2")
    assert path == f"{tmp_path}/sfgwas/out/party2/tractor_results.tsv"
    lines = Path(path).read_text().splitlines()
    assert lines[0].startswith("CHROM\tPOS\tID\tPHENO\tLAeff_AFR\t")
    assert lines[1].split("\t")[:4] == ["1", "1001", "rs1", "0"]

    # demo mode: the fixture's config has no labels and relative paths, and there is no snp_ids.txt
    (sfgwas_dir / "fixture").mkdir()
    write_snps(sfgwas_dir / "fixture", 3, ids=False)
    (config_dir / "configGlobal.toml").write_text("num_snps = 3\n")
    (config_dir / "configLocal.Party2.toml").write_text('snp_position_file = "fixture/snp_pos.txt"\n')
    lines = Path(tractor.make_tractor_results("2")).read_text().splitlines()
    assert lines[0].split("\t")[4] == "LAeff_anc0"
    assert lines[1].split("\t")[:4] == ["1", "1001", ".", "0"]
