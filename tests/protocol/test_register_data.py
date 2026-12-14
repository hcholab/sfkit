# sourcery skip: no-wildcard-imports
import copy
import shutil
from pathlib import Path
from typing import Callable, Generator

import pytest
from helper_functions_and_constants import mock_doc_ref_dict
from pytest_mock import MockerFixture

from sfkit.protocol import register_data


def test_register_data(mocker: Callable[..., Generator[MockerFixture, None, None]]):
    mocker.patch("sfkit.protocol.register_data.authenticate_user")
    mocker.patch(
        "sfkit.protocol.register_data.get_username", return_value="user@example.com"
    )
    mocker.patch("sfkit.protocol.register_data.update_firestore")
    mocker.patch(
        "sfkit.protocol.register_data.validate_sfgwas", return_value=("hi", "hello")
    )
    mocker.patch("sfkit.protocol.register_data.validate_mpcgwas")
    mocker.patch("sfkit.protocol.register_data.validate_pca")
    mocker.patch("sfkit.protocol.register_data.validate_skat", return_value="data_path")
    mocker.patch(
        "sfkit.protocol.register_data.validate_sftractor", return_value=("/geno/ch%d", "/data")
    )
    mocker.patch("sfkit.protocol.register_data.encrypt_mpcgwas")
    mocker.patch(
        "sfkit.protocol.register_data.checksumdir.dirhash", return_value="sha1hash"
    )
    mocker.patch("sfkit.protocol.register_data.open", mocker.mock_open())

    local_mock_doc_ref_dict = {
        "status": {"user@example.com": "start"},
        "participants": ["cp0@example.com", "user@example.com"],
        "study_type": "SF-GWAS",
        "description": "",
    }

    mocker.patch(
        "sfkit.protocol.register_data.get_doc_ref_dict",
        return_value=local_mock_doc_ref_dict,
    )

    # Test SF-GWAS
    register_data.register_data("geno_binary_file_prefix", "data_path")

    # Test MPC-GWAS
    local_mock_doc_ref_dict["study_type"] = "MPC-GWAS"
    register_data.register_data("geno_binary_file_prefix", "data_path")

    # Test PCA
    local_mock_doc_ref_dict["study_type"] = "PCA"
    register_data.register_data("geno_binary_file_prefix", "data_path")

    # Test SF-SKAT
    local_mock_doc_ref_dict["study_type"] = "SF-SKAT"
    register_data.register_data("geno_binary_file_prefix", "data_path")

    # Test SF-GWAS-TRACTOR
    local_mock_doc_ref_dict["study_type"] = "SF-GWAS-TRACTOR"
    register_data.register_data("geno_binary_file_prefix", "data_path")
    register_data.validate_sftractor.assert_called_once()

    # Test unknown study type
    local_mock_doc_ref_dict["study_type"] = "UNKNOWN-STUDY-TYPE"
    with pytest.raises(ValueError):
        register_data.register_data("geno_binary_file_prefix", "data_path")

    local_mock_doc_ref_dict["study_type"] = "SF-GWAS"
    local_mock_doc_ref_dict["description"] = "usingblocks-"
    mocker.patch(
        "sfkit.protocol.register_data.get_doc_ref_dict",
        return_value=local_mock_doc_ref_dict,
    )
    register_data.register_data("geno_binary_file_prefix", "data_path")

    local_mock_doc_ref_dict["status"]["user@example.com"] = "validated"
    mocker.patch(
        "sfkit.protocol.register_data.get_doc_ref_dict",
        return_value=local_mock_doc_ref_dict,
    )
    register_data.register_data("geno_binary_file_prefix", "data_path")


def test_register_data_tractor_data_path(mocker, tmp_path: Path):
    mocker.patch("sfkit.protocol.register_data.authenticate_user")
    mocker.patch("sfkit.protocol.register_data.get_username", return_value="user@example.com")
    mocker.patch("sfkit.protocol.register_data.update_firestore")
    mocker.patch("sfkit.protocol.register_data.constants.SFKIT_DIR", str(tmp_path))
    mocker.patch(
        "sfkit.protocol.register_data.validate_sftractor", return_value=("/data/geno/ch%d", "/data")
    )
    mocker.patch(
        "sfkit.protocol.register_data.get_doc_ref_dict",
        return_value={
            "status": {"user@example.com": "start"},
            "participants": ["cp0@example.com", "user@example.com"],
            "study_type": "SF-GWAS-TRACTOR",
            "description": "",
        },
    )

    assert register_data.register_data("", "") is True
    # like SF-GWAS: the genotype prefix, then the data path
    assert (tmp_path / "data_path.txt").read_text() == "/data/geno/ch%d\n/data\n"


def make_tractor_data(data_path: Path, num_inds: int, chrom_sizes: list) -> str:
    """the files an SF-Tractor data party registers; returns the genotype prefix"""
    (data_path / "geno").mkdir(parents=True)
    for chromosome in range(1, len(chrom_sizes) + 1):
        for suffix in ("pgen", "pvar", "psam"):
            (data_path / "geno" / f"ch{chromosome}.{suffix}").write_text("")
    (data_path / "pheno.txt").write_text("1.5\t0\n" * num_inds)
    (data_path / "cov.txt").write_text("0.1\t0.2\t0.3\n" * num_inds)
    (data_path / "sample_keep.txt").write_text("".join(f"f{i}\ti{i}\n" for i in range(num_inds)))
    (data_path / "snp_ids.txt").write_text("".join(f"rs{j}\n" for j in range(sum(chrom_sizes))))
    (data_path / "chrom_sizes.txt").write_text("".join(f"{size}\n" for size in chrom_sizes))
    (data_path / "tractor").mkdir()
    for block, size in enumerate(chrom_sizes):
        for stem in ("anc0.hapcount", "anc0.dosage", "anc1.dosage"):
            (data_path / "tractor" / f"{stem}.{block}.bin").write_bytes(b"\x01" * (num_inds * size))
    return str(data_path / "geno" / "ch%d")


def test_validate_sftractor(mocker, tmp_path: Path):
    def fail(condition: bool, message: str = "") -> None:
        if not condition:
            raise AssertionError(message)

    mocker.patch("sfkit.protocol.register_data.condition_or_fail", fail)
    data_path = tmp_path / "data"
    geno_prefix = make_tractor_data(data_path, 4, [3, 0, 2])
    doc_ref_dict = {
        "demo": False,
        "parameters": {
            "num_snps": {"value": "5"},
            "num_covs": {"value": "3"},
            "tractor_ancestry_labels": {"value": "AFR,EUR"},
            "tractor_count_threshold": {"value": "20"},
            "tractor_det_tol": {"value": "1e-6"},
        },
        "personal_parameters": {"a@a.com": {"NUM_INDS": {"value": "4"}}},
    }

    def validate(doc: dict = doc_ref_dict):
        return register_data.validate_sftractor(doc, "a@a.com", str(data_path), geno_prefix)

    assert validate() == (geno_prefix, str(data_path))

    # what validate_sfgwas checks, e.g. the number of individuals
    wrong = copy.deepcopy(doc_ref_dict)
    wrong["personal_parameters"]["a@a.com"]["NUM_INDS"]["value"] = "5"
    with pytest.raises(AssertionError, match="NUM_INDS does not match"):
        validate(wrong)

    # the Tractor parameters
    for key, value, message in [
        ("tractor_ancestry_labels", "AFR", "two different names"),
        ("tractor_ancestry_labels", "AFR,AFR", "two different names"),
        ("tractor_ancestry_labels", "AFR,EUR,AMR", "two different names"),
        ("tractor_count_threshold", "-1", "tractor_count_threshold"),
        ("tractor_det_tol", "small", "tractor_det_tol"),
    ]:
        wrong = copy.deepcopy(doc_ref_dict)
        wrong["parameters"][key]["value"] = value
        with pytest.raises(AssertionError, match=message):
            validate(wrong)

    # the covariates
    wrong = copy.deepcopy(doc_ref_dict)
    wrong["parameters"]["num_covs"]["value"] = "2"
    with pytest.raises(AssertionError, match=r"num_covs \(2\) does not match the number of columns in cov.txt \(3\)"):
        validate(wrong)

    # the chromosome sizes add up to num_snps
    (data_path / "chrom_sizes.txt").write_text("3\n0\n1\n")
    (data_path / "snp_ids.txt").write_text("".join(f"rs{j}\n" for j in range(5)))
    with pytest.raises(AssertionError, match="add up to 4 SNPs, but num_snps is 5"):
        validate()
    (data_path / "chrom_sizes.txt").write_text("3\n0\nx\n")
    with pytest.raises(AssertionError, match="line 3 of .*chrom_sizes.txt is not a number"):
        validate()
    (data_path / "chrom_sizes.txt").write_text("3\n0\n2\n")

    # every chromosome's PGEN files
    (data_path / "geno" / "ch3.pvar").unlink()
    with pytest.raises(AssertionError, match="Could not find .*/geno/ch3.pvar file"):
        validate()
    (data_path / "geno" / "ch3.pvar").write_text("")

    # every block's streams, each NUM_INDS x the block's SNPs bytes (an empty block has empty files)
    (data_path / "tractor" / "anc1.dosage.2.bin").unlink()
    with pytest.raises(AssertionError, match="Could not find .*/tractor/anc1.dosage.2.bin; convert Tractor's output"):
        validate()
    (data_path / "tractor" / "anc1.dosage.2.bin").write_bytes(b"\x00" * 7)
    with pytest.raises(
        AssertionError,
        match="anc1.dosage.2.bin has 7 bytes, but should have NUM_INDS x SNPs in chromosome 3 = 4 x 2 = 8",
    ):
        validate()
    (data_path / "tractor" / "anc1.dosage.2.bin").write_bytes(b"\x00" * 8)
    (data_path / "tractor" / "anc0.hapcount.1.bin").write_bytes(b"\x00")
    with pytest.raises(AssertionError, match="anc0.hapcount.1.bin has 1 bytes"):
        validate()
    (data_path / "tractor" / "anc0.hapcount.1.bin").write_bytes(b"")
    assert validate() == (geno_prefix, str(data_path))


def test_encrypt_mpcgwas(mocker: Callable[..., Generator[MockerFixture, None, None]]):
    mocker.patch("sfkit.protocol.register_data.update_firestore")
    mocker.patch("sfkit.protocol.register_data.encrypt_data")
    mocker.patch("sfkit.protocol.register_data.condition_or_fail")

    register_data.encrypt_mpcgwas("1", "PCA")
    register_data.encrypt_mpcgwas("1", "MPC-GWAS")

    mocker.patch(
        "sfkit.protocol.register_data.encrypt_data", side_effect=Exception("error")
    )
    register_data.encrypt_mpcgwas("1", "MPC-GWAS")


def test_validate_sfgwas(mocker: Callable[..., Generator[MockerFixture, None, None]]):
    mocker.patch("sfkit.protocol.register_data.validate_geno_binary_file_prefix")
    mocker.patch("sfkit.protocol.register_data.validate_data_path", lambda x: x)
    mocker.patch("sfkit.protocol.register_data.using_demo")
    mocker.patch("sfkit.protocol.register_data.validate_sfgwas_data")
    mocker.patch("sfkit.protocol.register_data.condition_or_fail")
    mocker.patch("sfkit.protocol.register_data.num_rows")

    register_data.validate_sfgwas(
        mock_doc_ref_dict, "a@a.com", "data_path", "geno_binary_file_prefix"
    )
    register_data.validate_sfgwas(
        mock_doc_ref_dict, "a@a.com", "demo", "geno_binary_file_prefix"
    )

    mock_doc_ref_dict_copy = copy.deepcopy(mock_doc_ref_dict)
    mock_doc_ref_dict_copy["personal_parameters"]["a@a.com"]["NUM_INDS"]["value"] = 5
    register_data.validate_sfgwas(
        mock_doc_ref_dict_copy, "a@a.com", "data_path", "geno_binary_file_prefix"
    )


def test_validate_mpcgwas(mocker: Callable[..., Generator[MockerFixture, None, None]]):
    mocker.patch("sfkit.protocol.register_data.validate_data_path", lambda x: x)
    mocker.patch("sfkit.protocol.register_data.using_demo")
    mocker.patch(
        "sfkit.protocol.register_data.validate_mpcgwas_data", return_value=(1, 1)
    )
    mocker.patch("sfkit.protocol.register_data.condition_or_fail")
    mocker.patch("sfkit.protocol.register_data.website_send_file")
    mocker.patch("sfkit.protocol.register_data.open")

    register_data.validate_mpcgwas(mock_doc_ref_dict, "a@a.com", "data_path", "1")
    register_data.validate_mpcgwas(mock_doc_ref_dict, "a@a.com", "demo", "0")


def test_validate_pca(mocker: Callable[..., Generator[MockerFixture, None, None]]):
    mocker.patch("sfkit.protocol.register_data.validate_data_path", lambda x: x)
    mocker.patch("sfkit.protocol.register_data.using_demo")
    mocker.patch("sfkit.protocol.register_data.num_rows")
    mocker.patch("sfkit.protocol.register_data.condition_or_fail")
    mocker.patch("sfkit.protocol.register_data.num_cols")

    register_data.validate_pca(mock_doc_ref_dict, "a@a.com", "data_path")
    register_data.validate_pca(mock_doc_ref_dict, "a@a.com", "demo")


def test_validate_skat(
    mocker: Callable[..., Generator[MockerFixture, None, None]], tmp_path: Path
):
    def fail(condition: bool, message: str = "") -> None:
        if not condition:
            raise AssertionError(message)

    mocker.patch("sfkit.protocol.register_data.condition_or_fail", fail)
    doc_ref_dict = {
        "demo": False,
        "parameters": {
            "ancestries": {"value": "eur"},
            "chromosomes": {"value": "21,22"},
            "global_max_maf": {"value": "0.01,0.001"},
            "phenotype_columns": {"value": "phenotype1,phenotype2"},
            "covariate_columns": {"value": "PC1,PC2,PC3"},
        },
    }

    # the layout written by `secure-rvas prepare --party 1` (A) and `--party 2` (B)
    def prepare(chr_dir: Path, cohort: str) -> Path:
        (chr_dir / cohort / "geno").mkdir(parents=True)
        if cohort == "B":
            (chr_dir / cohort / "private").mkdir()
        (chr_dir / "genes.txt").write_text("gene1\ngene2\n")
        (chr_dir / "block_sizes.txt").write_text("4\n0\n")
        (chr_dir / cohort / "cov.txt").write_text("1\t2\t3\n4\t5\t6\n")
        (chr_dir / cohort / "pheno.txt").write_text("1\t2\n3\t4\n")
        # the site cohort's allele counts per gene (gene2 has no variants), and its size
        (chr_dir / cohort / "allele_counts.txt").write_text("3 0 1 7\n\n")
        if cohort == "B":
            (chr_dir / cohort / "private_allele_counts.txt").write_text("2\n\n")
        (chr_dir / cohort / "cohort_size.txt").write_text("40\n")
        return chr_dir

    run_a, run_b = tmp_path / "a", tmp_path / "b"
    for chromosome in (21, 22):
        prepare(run_a / "prepared" / "EUR" / f"chr{chromosome}", "A")
        prepare(run_b / "prepared" / "EUR" / f"chr{chromosome}", "B")

    assert register_data.validate_skat(doc_ref_dict, "a@a.com", str(run_a), "1") == str(
        run_a
    )
    assert register_data.validate_skat(doc_ref_dict, "b@b.com", str(run_b), "2") == str(
        run_b
    )

    # secure-rvas reads the samples and the cohort size from the first chromosome only
    for name in ("cov.txt", "pheno.txt", "cohort_size.txt"):
        (run_a / "prepared" / "EUR" / "chr22" / "A" / name).unlink()
    assert register_data.validate_skat(doc_ref_dict, "a@a.com", str(run_a), "1") == str(
        run_a
    )

    # data prepared by a secure-rvas without global_max_maf lacks the allele counts
    allele_counts = run_a / "prepared" / "EUR" / "chr22" / "A" / "allele_counts.txt"
    allele_counts.unlink()
    with pytest.raises(
        AssertionError,
        match="Could not find .*/chr22/A/allele_counts.txt; prepare the data again",
    ):
        register_data.validate_skat(doc_ref_dict, "a@a.com", str(run_a), "1")
    allele_counts.write_text("3 0 1 7\n")
    with pytest.raises(
        AssertionError,
        match="allele_counts.txt and genes.txt in .*/chr22 have different number of rows",
    ):
        register_data.validate_skat(doc_ref_dict, "a@a.com", str(run_a), "1")
    allele_counts.write_text("3 0 1 7\n\n")
    private_allele_counts = run_b / "prepared" / "EUR" / "chr21" / "B" / "private_allele_counts.txt"
    private_allele_counts.unlink()
    with pytest.raises(
        AssertionError, match="Could not find .*/chr21/B/private_allele_counts.txt"
    ):
        register_data.validate_skat(doc_ref_dict, "b@b.com", str(run_b), "2")
    private_allele_counts.write_text("2\n\n")

    cohort_size = run_a / "prepared" / "EUR" / "chr21" / "A" / "cohort_size.txt"
    cohort_size.write_text("forty\n")
    with pytest.raises(AssertionError, match="cohort_size.txt must hold the number of samples"):
        register_data.validate_skat(doc_ref_dict, "a@a.com", str(run_a), "1")
    cohort_size.unlink()
    with pytest.raises(AssertionError, match="Could not find .*/chr21/A/cohort_size.txt"):
        register_data.validate_skat(doc_ref_dict, "a@a.com", str(run_a), "1")
    cohort_size.write_text("40\n")

    # each threshold is a separate analysis; secure-rvas accepts distinct ones in (0, 0.5]
    for thresholds in ("0.01,0.01", "0.6", "0", "nan", "0.01,rare"):
        wrong_parameters = copy.deepcopy(doc_ref_dict)
        wrong_parameters["parameters"]["global_max_maf"]["value"] = thresholds
        with pytest.raises(
            AssertionError, match=r"global_max_maf must list distinct thresholds in \(0, 0.5\]"
        ):
            register_data.validate_skat(wrong_parameters, "a@a.com", str(run_a), "1")

    # Cohort A's directory has neither B/ nor private genotypes
    with pytest.raises(AssertionError, match="Could not find .*/chr21/B/geno"):
        register_data.validate_skat(doc_ref_dict, "b@b.com", str(run_a), "2")

    (run_b / "prepared" / "EUR" / "chr22" / "B" / "private").rmdir()
    with pytest.raises(AssertionError, match="Could not find .*/chr22/B/private"):
        register_data.validate_skat(doc_ref_dict, "b@b.com", str(run_b), "2")

    wrong_parameters = copy.deepcopy(doc_ref_dict)
    wrong_parameters["parameters"]["covariate_columns"]["value"] = "PC1,PC2"
    with pytest.raises(AssertionError, match="covariate_columns does not match"):
        register_data.validate_skat(wrong_parameters, "a@a.com", str(run_a), "1")
    wrong_parameters["parameters"]["covariate_columns"]["value"] = "PC1,PC2,PC1"
    with pytest.raises(AssertionError, match="covariate_columns must not repeat a name"):
        register_data.validate_skat(wrong_parameters, "a@a.com", str(run_a), "1")

    # studies created before covariate_columns hold only the number of covariates,
    # and no global_max_maf
    old_parameters = copy.deepcopy(doc_ref_dict)
    del old_parameters["parameters"]["covariate_columns"]
    del old_parameters["parameters"]["global_max_maf"]
    old_parameters["parameters"]["num_cov"] = {"value": 3}
    assert register_data.validate_skat(old_parameters, "a@a.com", str(run_a), "1") == str(
        run_a
    )

    wrong_parameters = copy.deepcopy(doc_ref_dict)
    wrong_parameters["parameters"]["phenotype_columns"]["value"] = "phenotype1"
    with pytest.raises(AssertionError, match="phenotype_columns does not match"):
        register_data.validate_skat(wrong_parameters, "a@a.com", str(run_a), "1")

    # every chromosome and ancestry analyzed must have been prepared
    wrong_parameters = copy.deepcopy(doc_ref_dict)
    wrong_parameters["parameters"]["chromosomes"]["value"] = "all"
    with pytest.raises(AssertionError, match="Could not find .*/EUR/chr1$"):
        register_data.validate_skat(wrong_parameters, "a@a.com", str(run_a), "1")
    wrong_parameters = copy.deepcopy(doc_ref_dict)
    wrong_parameters["parameters"]["ancestries"]["value"] = "EUR,ALL"
    with pytest.raises(AssertionError, match="Could not find .*/ALL/chr21$"):
        register_data.validate_skat(wrong_parameters, "a@a.com", str(run_a), "1")

    (run_a / "prepared" / "EUR" / "chr21" / "A" / "pheno.txt").write_text("1\t2\n")
    with pytest.raises(AssertionError, match="different number of rows"):
        register_data.validate_skat(doc_ref_dict, "a@a.com", str(run_a), "1")

    # `secure-rvas prepare` links prepared/ into cache/prepared by absolute path, so the
    # links dangle where run_dir is mounted elsewhere; the cache is then used directly
    run_c = tmp_path / "c"
    (run_c / "prepared" / "EUR").mkdir(parents=True)
    for chromosome in (21, 22):
        prepare(run_c / "cache" / "prepared" / "EUR" / f"chr{chromosome}", "A")
        (run_c / "prepared" / "EUR" / f"chr{chromosome}").symlink_to(
            f"/elsewhere/cache/prepared/EUR/chr{chromosome}"
        )
    assert register_data.validate_skat(doc_ref_dict, "a@a.com", str(run_c), "1") == str(
        run_c
    )

    shutil.rmtree(run_c / "cache")
    with pytest.raises(
        AssertionError, match="chr21 is a broken link to /elsewhere/cache/prepared/EUR/chr21"
    ):
        register_data.validate_skat(doc_ref_dict, "a@a.com", str(run_c), "1")

    with pytest.raises(AssertionError, match="Could not find .*/chr21$"):
        register_data.validate_skat(doc_ref_dict, "a@a.com", str(tmp_path), "1")

    # results and metrics land in data_path, in whichever directories already exist
    run_d = tmp_path / "d"
    for chromosome in (21, 22):
        prepare(run_d / "prepared" / "EUR" / f"chr{chromosome}", "A")
    (run_d / "secure").mkdir()
    unwritable = [str(run_d / "secure")]
    mocker.patch(
        "sfkit.protocol.register_data.os.access",
        side_effect=lambda path, mode: path not in unwritable,
    )
    with pytest.raises(AssertionError, match="/d/secure must be writable"):
        register_data.validate_skat(doc_ref_dict, "a@a.com", str(run_d), "1")
    unwritable[:] = [str(run_d)]
    with pytest.raises(AssertionError, match="/d must be writable"):
        register_data.validate_skat(doc_ref_dict, "a@a.com", str(run_d), "1")
    # each global_max_maf threshold has its own results directory, e.g. left by an earlier run
    (run_d / "secure" / "EUR" / "maf0.001").mkdir(parents=True)
    unwritable[:] = [str(run_d / "secure" / "EUR" / "maf0.001")]
    with pytest.raises(AssertionError, match="/d/secure/EUR/maf0.001 must be writable"):
        register_data.validate_skat(doc_ref_dict, "a@a.com", str(run_d), "1")
    unwritable.clear()
    assert register_data.validate_skat(doc_ref_dict, "a@a.com", str(run_d), "1") == str(
        run_d
    )


def test_validate_geno_binary_file_prefix(
    mocker: Callable[..., Generator[MockerFixture, None, None]],
):
    # sourcery skip: remove-redundant-fstring
    mocker.patch("sfkit.protocol.register_data.input", return_value="demo")
    mocker.patch("sfkit.protocol.register_data.os.path.isabs", return_value=False)

    assert register_data.validate_geno_binary_file_prefix("") == "demo"

    mocker.patch("sfkit.protocol.register_data.input", return_value="")
    with pytest.raises(SystemExit) as pytest_wrapped_e:
        register_data.validate_geno_binary_file_prefix("geno_binary_file_prefix")

    mocker.patch("sfkit.protocol.register_data.constants.IS_DOCKER", True)
    mocker.patch("sfkit.protocol.register_data.os.path.isabs", return_value=True)
    mocker.patch("os.path.exists", return_value=True)
    assert register_data.validate_geno_binary_file_prefix("") == "/data/geno/ch%d"


def test_validate_data_path(
    mocker: Callable[..., Generator[MockerFixture, None, None]],
):
    mocker.patch("sfkit.protocol.register_data.input", return_value="demo")
    mocker.patch("sfkit.protocol.register_data.os.path.isabs", return_value=False)

    assert register_data.validate_data_path("") == "demo"

    mocker.patch("sfkit.protocol.register_data.input", return_value="")
    with pytest.raises(SystemExit) as pytest_wrapped_e:
        register_data.validate_data_path("data_path")

    mocker.patch("sfkit.protocol.register_data.constants.IS_DOCKER", True)
    mocker.patch("sfkit.protocol.register_data.os.path.isabs", return_value=True)
    mocker.patch("os.path.exists", return_value=True)
    assert register_data.validate_data_path("") == "/data"


def test_validate_sfgwas_data(
    mocker: Callable[..., Generator[MockerFixture, None, None]],
):
    mocker.patch("sfkit.protocol.register_data.condition_or_fail")
    mocker.patch("sfkit.protocol.register_data.os.path.isfile", return_value=True)
    mocker.patch("sfkit.protocol.register_data.num_rows", return_value=1)
    mocker.patch("sfkit.protocol.register_data.find_duplicate_line")

    assert (
        register_data.validate_sfgwas_data("geno_binary_file_prefix%d", "data_path")
        == 1
    )


def test_validate_mpcgwas_data(
    mocker: Callable[..., Generator[MockerFixture, None, None]],
):
    mocker.patch("sfkit.protocol.register_data.num_rows", return_value=1)
    mocker.patch("sfkit.protocol.register_data.num_cols", return_value=1)
    mocker.patch("sfkit.protocol.register_data.condition_or_fail")
    mocker.patch("sfkit.protocol.register_data.find_duplicate_line")

    assert register_data.validate_mpcgwas_data("data_path") == (1, 1)


def test_num_rows(mocker: Callable[..., Generator[MockerFixture, None, None]]):
    mocker.patch("sfkit.protocol.register_data.open", return_value=[1, 2, 3])

    assert register_data.num_rows("data_path") == 3


def test_num_cols(mocker: Callable[..., Generator[MockerFixture, None, None]]):
    # mock open to something that I can call readline on
    mocker.patch("sfkit.protocol.register_data.open", return_value=MockFile())

    assert register_data.num_cols("data_path") == 3


def test_using_demo(mocker: Callable[..., Generator[MockerFixture, None, None]]):
    mocker.patch("sfkit.protocol.register_data.update_firestore")

    with pytest.raises(SystemExit) as pytest_wrapped_e:
        register_data.using_demo()


def test_find_duplicate_line(tmpdir: Path) -> None:
    # sourcery skip: extract-duplicate-method
    tmpdir = Path(str(tmpdir))

    # Create a file with some content, including a duplicate line
    file_with_duplicates = tmpdir / "file_with_duplicates.txt"
    with file_with_duplicates.open("w") as f:
        f.write("Line 1\n")
        f.write("Line 2\n")
        f.write("Line 2\n")
        f.write("Line 3\n")
        f.write("Line 4\n")

    # Test with a file containing a duplicate line
    duplicate_line = register_data.find_duplicate_line(str(file_with_duplicates))
    assert duplicate_line == "Line 2", f"Expected 'Line 2', but got {duplicate_line}"

    # Create a file with no duplicate lines
    file_without_duplicates = tmpdir / "file_without_duplicates.txt"
    with file_without_duplicates.open("w") as f:
        f.write("Line 1\n")
        f.write("Line 2\n")
        f.write("Line 3\n")
        f.write("Line 4\n")

    # Test with a file containing no duplicate lines
    no_duplicate_line = register_data.find_duplicate_line(str(file_without_duplicates))
    assert no_duplicate_line is None, f"Expected None, but got {no_duplicate_line}"


class MockFile:
    def readline(self):
        return "1 2 3"
