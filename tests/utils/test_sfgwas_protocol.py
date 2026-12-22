# sourcery skip: no-wildcard-imports
from pathlib import Path

import pytest
import tomlkit
from helper_functions_and_constants import *

from sfkit.utils import sfgwas_protocol


def test_run_sfgwas_protocol(mocker):
    mocker.patch("sfkit.utils.sfgwas_protocol.install_sfgwas")
    mocker.patch("sfkit.utils.sfgwas_protocol.generate_shared_keys")
    mocker.patch("sfkit.utils.sfgwas_protocol.update_config_local")
    mocker.patch("sfkit.utils.sfgwas_protocol.update_config_global")
    mocker.patch("sfkit.utils.sfgwas_protocol.update_config_global_phase")
    mocker.patch("sfkit.utils.sfgwas_protocol.update_sfgwas_go")
    mocker.patch("sfkit.utils.sfgwas_protocol.build_sfgwas")
    mocker.patch("sfkit.utils.sfgwas_protocol.sync_with_other_vms")
    mocker.patch("sfkit.utils.sfgwas_protocol.start_sfgwas")

    sfgwas_protocol.run_sfgwas_protocol("1", demo=True)
    sfgwas_protocol.generate_shared_keys.assert_not_called()

    sfgwas_protocol.run_sfgwas_protocol("1")
    sfgwas_protocol.generate_shared_keys.assert_called_once()

    mocker.patch("sfkit.utils.sfgwas_protocol.constants.IS_DOCKER", True)
    sfgwas_protocol.run_sfgwas_protocol("1")


def test_run_sfgwas_protocol_tractor(mocker):
    for name in [
        "generate_shared_keys",
        "update_config_local",
        "update_config_local_demo",
        "update_config_global",
        "update_config_global_phase",
        "sync_with_other_vms",
        "start_sfgwas",
    ]:
        mocker.patch(f"sfkit.utils.sfgwas_protocol.{name}")
    mocker.patch("sfkit.utils.sfgwas_protocol.constants.IS_DOCKER", True)

    # SF-Tractor runs sfgwas's "tractor" protocol, on config/tractor
    sfgwas_protocol.run_sfgwas_protocol("2", "", False, None, protocol="tractor")
    sfgwas_protocol.update_config_local.assert_called_once_with("2", "tractor", cli_defined_params=None)
    sfgwas_protocol.update_config_global.assert_called_once_with("tractor")
    sfgwas_protocol.update_config_global_phase.assert_called_once_with("", False, "tractor")
    sfgwas_protocol.start_sfgwas.assert_called_once_with("2", False, "tractor")
    sfgwas_protocol.update_config_local_demo.assert_not_called()

    sfgwas_protocol.run_sfgwas_protocol("1", "", True, None, protocol="tractor")
    sfgwas_protocol.update_config_local_demo.assert_called_once_with("tractor")
    sfgwas_protocol.start_sfgwas.assert_called_with("1", True, "tractor")


def test_install_sfgwas(mocker):
    mocker.patch("sfkit.utils.sfgwas_protocol.os.chdir")
    mocker.patch("sfkit.utils.sfgwas_protocol.run_command")
    mocker.patch("sfkit.utils.sfgwas_protocol.update_firestore")
    mocker.patch("sfkit.utils.sfgwas_protocol.os.path.isdir", return_value=True)
    mocker.patch("sfkit.utils.sfgwas_protocol.condition_or_fail")
    mocker.patch("sfkit.utils.sfgwas_protocol.install_go")

    sfgwas_protocol.install_sfgwas()

    mocker.patch("sfkit.utils.sfgwas_protocol.os.path.isdir", return_value=False)
    sfgwas_protocol.install_sfgwas()


def test_generate_shared_keys(mocker):
    undo_mock_changes()
    mocker.patch("sfkit.utils.sfgwas_protocol.get_doc_ref_dict", mock_get_doc_ref_dict)
    mocker.patch("sfkit.utils.sfgwas_protocol.open")
    mocker.patch("sfkit.utils.sfgwas_protocol.time.sleep", mock_sleep)
    mocker.patch("sfkit.utils.sfgwas_protocol.PrivateKey")
    mocker.patch("sfkit.utils.sfgwas_protocol.PublicKey")
    mocker.patch("sfkit.utils.sfgwas_protocol.condition_or_fail")
    mocker.patch("sfkit.utils.sfgwas_protocol.Box")
    mocker.patch("sfkit.utils.sfgwas_protocol.update_firestore")

    sfgwas_protocol.generate_shared_keys(0)
    undo_mock_changes()
    sfgwas_protocol.generate_shared_keys(1)


def test_update_config_local(mocker):
    mocker.patch("sfkit.utils.sfgwas_protocol.get_doc_ref_dict", mock_get_doc_ref_dict)
    mocker.patch("sfkit.utils.sfgwas_protocol.tomlkit.parse", mock_toml_load)
    mocker.patch("sfkit.utils.sfgwas_protocol.shutil.copyfile", mock_copyfile)
    mocker.patch("sfkit.utils.sfgwas_protocol.update_data_file_paths")
    mocker.patch("sfkit.utils.sfgwas_protocol.open")
    mocker.patch("sfkit.utils.sfgwas_protocol.tomlkit.dumps")
    mocker.patch("sfkit.utils.sfgwas_protocol.use_existing_config")

    sfgwas_protocol.update_config_local("0", "good path")
    sfgwas_protocol.update_config_local("1", "bad path")

    mock_doc_ref_dict["description"] = "usingblocks-TEST"
    sfgwas_protocol.update_config_local("0", "good path")


def test_update_data_file_paths(mocker, tmp_path):
    def fail(condition: bool, message: str = "") -> None:
        if not condition:
            raise AssertionError(message)

    mocker.patch("sfkit.utils.sfgwas_protocol.condition_or_fail", fail)
    mocker.patch(
        "sfkit.utils.sfgwas_protocol.get_file_paths", return_value=["/geno/ch%d", str(tmp_path)]
    )
    (tmp_path / "chrom_sizes.txt").write_text("10\n20\n5\n")

    data = {}
    sfgwas_protocol.update_data_file_paths(data)
    assert data["geno_binary_file_prefix"] == "/geno/ch%d"
    assert data["snp_ids_file"] == f"{tmp_path}/snp_ids.txt"
    assert data["geno_count_file"] == f"{tmp_path}/all.gcount.transpose.bin"
    # one block per line of chrom_sizes.txt (with pgen, block b is chromosome b + 1)
    assert data["geno_num_blocks"] == 3
    assert "tractor_geno_prefix_a" not in data

    sfgwas_protocol.update_data_file_paths(data, "tractor")
    assert data["tractor_geno_prefix_a"] == f"{tmp_path}/tractor/anc0.hapcount"
    assert data["tractor_geno_prefix_amr"] == f"{tmp_path}/tractor/anc0.dosage"
    assert data["tractor_geno_prefix_eur"] == f"{tmp_path}/tractor/anc1.dosage"

    (tmp_path / "chrom_sizes.txt").write_text("10\nchr2\n")
    with pytest.raises(AssertionError, match="line 2 of .*chrom_sizes.txt"):
        sfgwas_protocol.update_data_file_paths({})
    (tmp_path / "chrom_sizes.txt").unlink()
    with pytest.raises(AssertionError, match="Could not find .*chrom_sizes.txt"):
        sfgwas_protocol.update_data_file_paths({})


# the parts of sfgwas config templates that must not leak into a study's run: debugging
# (debug = true reveals intermediate values) and fixture settings
UNSAFE_GLOBAL_TEMPLATE = """num_main_parties = 2
hub_party_id = 1
debug = true
ckks_params = "PN14QP438"
phase = ""
mpc_num_threads = 4
mpc_field_size = 256
mpc_data_bits = 60
mpc_frac_bits = 30
num_inds = [0, 20, 20]
num_snps = 30
num_covs = 2
num_pheno = 1
geno_file_format = "blocks"
use_precomputed_geno_count = false
geno_num_blocks = 1
use_cached_qc = true
skip_qc = true
gmiss = 1.0
maf_lb = 0.0
hwe_ub = 1e9
snp_dist_thres = 1
use_cached_pca = true
skip_pca = true
num_pcs_to_remove = 0
use_cached_combined_q = true
blocks_for_assoc_test = [1]
use_plain_mult_phase_3 = true
use_eigen_cov_ortho = true
use_tractor_phase_3 = true
tractor_count_threshold = 5
tractor_det_tol = 1e-9

[servers.party0]
ipaddr = "127.0.0.1"
ports = { party1 = "59020", party2 = "59040" }

[servers.party1]
ipaddr = "127.0.0.1"
ports = { party2 = "59060" }

[servers.party2]
ipaddr = "127.0.0.1"
ports = {}
"""


def make_sfgwas_doc_ref_dict(study_type: str = "SF-GWAS-TRACTOR") -> dict:
    participants = ["Broad", "a@a.com", "b@b.com"]
    parameters = {
        "num_snps": {"value": "1000"},
        "num_covs": {"value": "3"},
        "num_pcs_to_remove": {"value": "4"},
        "skip_qc": {"value": "false"},
        "use_cached_qc": {"value": "false"},
        "use_cached_pca": {"value": "false"},
        "use_cached_power_iter": {"value": "false"},
        "imiss_ub": {"value": 1},
        "het_lb": {"value": 0.0},
        "het_ub": {"value": 0.1},
        "gmiss": {"value": 0.05},
        "maf_lb": {"value": "0.01"},
        "hwe_ub": {"value": 28.374},
        "snp_dist_thres": {"value": 100000},
    }
    if study_type == "SF-GWAS-TRACTOR":
        parameters["tractor_count_threshold"] = {"value": "20"}
        parameters["tractor_det_tol"] = {"value": "1e-6"}
        parameters["tractor_ancestry_labels"] = {"value": "AFR, EUR"}
    return {
        "study_type": study_type,
        "description": "",
        "participants": participants,
        "parameters": parameters,
        "advanced_parameters": {
            "iter_per_eigenval": {"value": 5},
            "num_oversampling": {"value": 10},
            # a float where sfgwas expects an integer would make it fail to read the config
            "num_power_iters": {"value": "20.0"},
            "mpc_field_size": {"value": 256},
            "mpc_data_bits": {"value": 60},
            "mpc_frac_bits": {"value": 30},
        },
        "personal_parameters": {
            participant: {
                "NUM_INDS": {"value": str(100 * i)},
                "IP_ADDRESS": {"value": f"10.0.0.{i}"},
                "PORTS": {"value": ",".join(str(8000 + 100 * i + 20 * j) for j in range(3))},
            }
            for i, participant in enumerate(participants)
        },
    }


def write_global_template(tmp_path: Path, protocol: str, text: str = UNSAFE_GLOBAL_TEMPLATE) -> Path:
    config_dir = tmp_path / "sfgwas" / "config" / protocol
    config_dir.mkdir(parents=True, exist_ok=True)
    path = config_dir / "configGlobal.toml"
    path.write_text(text)
    return path


def test_update_config_global_tractor(mocker, tmp_path):
    mocker.patch("sfkit.utils.sfgwas_protocol.constants.EXECUTABLES_PREFIX", f"{tmp_path}/")
    doc_ref_dict = make_sfgwas_doc_ref_dict()
    mocker.patch("sfkit.utils.sfgwas_protocol.get_doc_ref_dict", return_value=doc_ref_dict)
    path = write_global_template(tmp_path, "tractor")

    sfgwas_protocol.update_config_global("tractor")
    config = tomlkit.parse(path.read_text()).unwrap()

    assert config["debug"] is False
    assert config["geno_file_format"] == "pgen"
    assert config["use_precomputed_geno_count"] is True
    assert config["use_tractor_phase_3"] is True
    assert config["num_inds"] == [0, 100, 200]
    assert config["num_snps"] == 1000
    assert config["num_covs"] == 3
    assert config["num_main_parties"] == 2
    # the study's settings replace the fixture's, with the types sfgwas expects
    assert (config["skip_qc"], config["use_cached_qc"], config["use_cached_pca"]) == (False, False, False)
    assert (config["gmiss"], config["maf_lb"], config["snp_dist_thres"]) == (0.05, 0.01, 100000)
    assert isinstance(config["imiss_ub"], float) and config["imiss_ub"] == 1.0
    assert isinstance(config["num_power_iters"], int) and config["num_power_iters"] == 20
    assert config["num_pcs_to_remove"] == 4 and config["skip_pca"] is False
    # settings the website does not have take SF-GWAS's defaults instead of the template's
    assert config["hwe_ub"] == 28.374
    assert config["use_cached_combined_q"] is False
    assert config["blocks_for_assoc_test"] == []
    assert config["use_eigen_cov_ortho"] is False
    assert config["use_cached_power_iter"] is False
    # and the Tractor parameters, with the labels as a list for post-processing
    assert config["tractor_count_threshold"] == 20
    assert config["tractor_det_tol"] == 1e-6
    assert config["tractor_ancestry_labels"] == ["AFR", "EUR"]
    # only data parties have blocks (set in their local configs), and the phenotype count comes from the data
    assert "geno_num_blocks" not in config
    assert "num_pheno" not in config
    # left as the template has it
    assert config["use_plain_mult_phase_3"] is True
    assert config["servers"]["party1"] == {"ipaddr": "10.0.0.1", "ports": {"party0": "8100", "party2": "8140"}}

    # removing no PCs skips PCA
    doc_ref_dict["parameters"]["num_pcs_to_remove"]["value"] = "0"
    sfgwas_protocol.update_config_global("tractor")
    assert tomlkit.parse(path.read_text())["skip_pca"] is True

    # the blocks mode of some SF-GWAS studies does not apply to Tractor
    doc_ref_dict["description"] = "usingblocks-lung"
    write_global_template(tmp_path, "tractor")
    sfgwas_protocol.update_config_global("tractor")
    assert tomlkit.parse(path.read_text())["debug"] is False


def test_update_config_global_tractor_invalid_parameters(mocker, tmp_path):
    def fail(condition: bool, message: str = "") -> None:
        if not condition:
            raise AssertionError(message)

    mocker.patch("sfkit.utils.sfgwas_protocol.condition_or_fail", fail)
    mocker.patch("sfkit.utils.sfgwas_protocol.constants.EXECUTABLES_PREFIX", f"{tmp_path}/")
    doc_ref_dict = make_sfgwas_doc_ref_dict()
    mocker.patch("sfkit.utils.sfgwas_protocol.get_doc_ref_dict", return_value=doc_ref_dict)
    write_global_template(tmp_path, "tractor")

    doc_ref_dict["parameters"]["tractor_ancestry_labels"]["value"] = "AMR"
    with pytest.raises(AssertionError, match="tractor_ancestry_labels must be two different names"):
        sfgwas_protocol.update_config_global("tractor")
    doc_ref_dict["parameters"]["tractor_ancestry_labels"]["value"] = "AMR,EUR"
    doc_ref_dict["parameters"]["tractor_count_threshold"]["value"] = "2.5"
    with pytest.raises(AssertionError, match="tractor_count_threshold"):
        sfgwas_protocol.update_config_global("tractor")
    doc_ref_dict["parameters"]["tractor_count_threshold"]["value"] = "20"
    doc_ref_dict["parameters"]["gmiss"]["value"] = "a lot"
    with pytest.raises(AssertionError, match="gmiss must be of type float"):
        sfgwas_protocol.update_config_global("tractor")
    doc_ref_dict["parameters"]["gmiss"]["value"] = 0.1
    doc_ref_dict["parameters"]["num_covs"]["value"] = ""
    with pytest.raises(AssertionError, match="num_covs is not set"):
        sfgwas_protocol.update_config_global("tractor")


def test_update_config_global_gwas_and_pca(mocker, tmp_path):
    mocker.patch("sfkit.utils.sfgwas_protocol.constants.EXECUTABLES_PREFIX", f"{tmp_path}/")
    doc_ref_dict = make_sfgwas_doc_ref_dict("SF-GWAS")
    mocker.patch("sfkit.utils.sfgwas_protocol.get_doc_ref_dict", return_value=doc_ref_dict)

    path = write_global_template(tmp_path, "gwas")
    sfgwas_protocol.update_config_global()
    config = tomlkit.parse(path.read_text()).unwrap()
    assert config["debug"] is False
    assert config["use_tractor_phase_3"] is False
    assert config["skip_qc"] is False and config["skip_pca"] is False
    assert config["num_snps"] == 1000
    assert "tractor_ancestry_labels" not in config

    # only networking for Secure-DTI
    path = write_global_template(tmp_path, "gwas")
    sfgwas_protocol.update_config_global(network_only=True)
    config = tomlkit.parse(path.read_text()).unwrap()
    assert config["debug"] is True and config["num_snps"] == 30
    assert config["servers"]["party2"]["ipaddr"] == "10.0.0.2"

    # PCA's config takes num_columns, and none of SF-GWAS's settings
    doc_ref_dict["parameters"] = {"num_columns": {"value": "7"}}
    doc_ref_dict["advanced_parameters"] = {}
    path = write_global_template(tmp_path, "pca", 'num_rows = [0, 1, 1]\nnum_columns = 1\n')
    sfgwas_protocol.update_config_global("pca")
    config = tomlkit.parse(path.read_text()).unwrap()
    assert config["num_columns"] == 7 and config["num_rows"] == [0, 100, 200]
    assert "debug" not in config and "num_snps" not in config


def test_to_type_of(mocker):
    def fail(condition: bool, message: str = "") -> None:
        if not condition:
            raise AssertionError(message)

    mocker.patch("sfkit.utils.sfgwas_protocol.condition_or_fail", fail)
    assert sfgwas_protocol.to_type_of(5, "k", "5.0") == 5
    assert sfgwas_protocol.to_type_of(0.5, "k", "1") == 1.0
    assert sfgwas_protocol.to_type_of(False, "k", "true") is True
    assert sfgwas_protocol.to_type_of([], "k", "1, 3") == [1, 3]
    assert sfgwas_protocol.to_type_of([], "k", "") == []
    assert sfgwas_protocol.to_type_of("x", "k", "abc") == "abc"
    for default, value in [(5, "5.5"), (5, "true"), (0.5, "no"), (False, "1"), ([], "1,b")]:
        with pytest.raises(AssertionError, match="k must be of type"):
            sfgwas_protocol.to_type_of(default, "k", value)


def test_update_config_local_tractor(mocker, tmp_path):
    mocker.patch("sfkit.utils.sfgwas_protocol.constants.EXECUTABLES_PREFIX", f"{tmp_path}/")
    mocker.patch("sfkit.utils.sfgwas_protocol.constants.SFKIT_DIR", str(tmp_path / "sfkit"))
    doc_ref_dict = make_sfgwas_doc_ref_dict()
    doc_ref_dict["description"] = "usingblocks-lung"
    doc_ref_dict["personal_parameters"]["b@b.com"]["NUM_CPUS"] = {"value": "4"}
    mocker.patch("sfkit.utils.sfgwas_protocol.get_doc_ref_dict", return_value=doc_ref_dict)
    use_existing_config = mocker.patch("sfkit.utils.sfgwas_protocol.use_existing_config")
    data_path = tmp_path / "data"
    data_path.mkdir()
    (data_path / "chrom_sizes.txt").write_text("600\n400\n")
    mocker.patch("sfkit.utils.sfgwas_protocol.get_file_paths", return_value=("/data/geno/ch%d", str(data_path)))
    config_dir = tmp_path / "sfgwas" / "config" / "tractor"
    config_dir.mkdir(parents=True)
    path = config_dir / "configLocal.Party2.toml"
    path.write_text('output_dir = "out/party2_tractor"\ngeno_num_blocks = 1\n')

    sfgwas_protocol.update_config_local("2", "tractor")
    use_existing_config.assert_not_called()
    config = tomlkit.parse(path.read_text()).unwrap()
    assert config["geno_num_blocks"] == 2
    assert config["tractor_geno_prefix_eur"] == f"{data_path}/tractor/anc1.dosage"
    assert config["output_dir"] == "out/party2" and config["cache_dir"] == "cache/party2"
    assert config["local_num_threads"] == 4
    # below 8 threads, at least one block at a time (sfgwas divides the threads by this)
    assert config["assoc_num_blocks_parallel"] == 1


def test_update_config_local_demo(mocker, tmp_path):
    mocker.patch("sfkit.utils.sfgwas_protocol.constants.EXECUTABLES_PREFIX", f"{tmp_path}/")
    config_dir = tmp_path / "sfgwas" / "config" / "tractor"
    config_dir.mkdir(parents=True)
    for role in range(3):
        (config_dir / f"configLocal.Party{role}.toml").write_text(
            f'output_dir = "out/party{role}_tractor"\ncache_dir = "cache/party{role}_tractor"\nlocal_num_threads = 4\n'
        )

    sfgwas_protocol.update_config_local_demo("tractor")
    for role in range(3):
        config = tomlkit.parse((config_dir / f"configLocal.Party{role}.toml").read_text()).unwrap()
        assert config == {"output_dir": f"out/party{role}", "cache_dir": f"cache/party{role}", "local_num_threads": 4}


def test_update_config_global(mocker):
    mocker.patch("sfkit.utils.sfgwas_protocol.get_doc_ref_dict", mock_get_doc_ref_dict)
    mocker.patch("sfkit.utils.sfgwas_protocol.tomlkit.parse", mock_toml_load)
    mocker.patch("sfkit.utils.sfgwas_protocol.open")
    mocker.patch("sfkit.utils.sfgwas_protocol.tomlkit.dumps")
    mocker.patch("sfkit.utils.sfgwas_protocol.condition_or_fail")
    mocker.patch("sfkit.utils.sfgwas_protocol.to_float_int_or_bool")

    sfgwas_protocol.update_config_global()

    mock_doc_ref_dict["description"] = "TEST"
    sfgwas_protocol.update_config_global()


def test_update_config_global_phase(mocker):
    mocker.patch("sfkit.utils.sfgwas_protocol.tomlkit.parse", mock_toml_load)
    mocker.patch("sfkit.utils.sfgwas_protocol.open")
    mocker.patch("sfkit.utils.sfgwas_protocol.tomlkit.dumps")

    sfgwas_protocol.update_config_global_phase("1", False)
    sfgwas_protocol.update_config_global_phase("2", False)
    sfgwas_protocol.update_config_global_phase("3", True)


def test_update_config_global_phase_tractor_demo(mocker, tmp_path):
    mocker.patch("sfkit.utils.sfgwas_protocol.constants.EXECUTABLES_PREFIX", f"{tmp_path}/")
    path = write_global_template(tmp_path, "tractor", 'phase = "1"\nnum_pcs_to_remove = 0\nnum_power_iters = 1\n')

    # the Tractor demo keeps its fixture's settings
    sfgwas_protocol.update_config_global_phase("", True, "tractor")
    assert tomlkit.parse(path.read_text()).unwrap() == {"phase": "", "num_pcs_to_remove": 0, "num_power_iters": 1}


def test_update_sfgwas_go(mocker):
    mocker.patch("sfkit.utils.sfgwas_protocol.fileinput.input", mock_fileinput_input)

    sfgwas_protocol.update_sfgwas_go()


def test_build_sfgwas(mocker):
    mocker.patch("sfkit.utils.sfgwas_protocol.os.chdir")
    mocker.patch("sfkit.utils.sfgwas_protocol.run_command")
    mocker.patch("sfkit.utils.sfgwas_protocol.update_firestore")

    sfgwas_protocol.build_sfgwas()


def test_sync_with_other_vms(mocker):
    mocker.patch("sfkit.utils.sfgwas_protocol.update_firestore")
    mocker.patch(
        "sfkit.utils.sfgwas_protocol.get_doc_ref_dict",
        side_effect=lambda: copy.deepcopy(mock_doc_ref_dict_syncing_up),
    )
    sleep = mocker.patch("sfkit.utils.sfgwas_protocol.time.sleep")

    sfgwas_protocol.sync_with_other_vms("2", True)
    sleep.assert_not_called()

    # by default, each role starts 15 seconds after the previous one
    sfgwas_protocol.sync_with_other_vms("2", False)
    sleep.assert_called_once_with(30)

    sleep.reset_mock()
    sfgwas_protocol.sync_with_other_vms("2", False, skip_cp0=True, stagger=0)
    sleep.assert_called_once_with(0)


def test_start_sfgwas(mocker):
    mocker.patch("sfkit.utils.sfgwas_protocol.boot_sfkit_proxy")
    mocker.patch("sfkit.utils.sfgwas_protocol.update_firestore")
    mocker.patch("sfkit.utils.sfgwas_protocol.run_sfprotocol_with_task_updates")
    mocker.patch("sfkit.utils.sfgwas_protocol.post_process_results")
    mocker.patch("sfkit.utils.sfgwas_protocol.os.chdir")

    sfgwas_protocol.start_sfgwas("0")
    sfgwas_protocol.start_sfgwas("1")
    sfgwas_protocol.start_sfgwas("2", demo=True, protocol="garbage")

    mocker.patch("sfkit.utils.sfgwas_protocol.constants.IS_DOCKER", True)
    sfgwas_protocol.start_sfgwas("2", demo=True, protocol="garbage")
