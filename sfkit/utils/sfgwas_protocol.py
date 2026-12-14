"""
Run the sfgwas protocol
"""

import copy
import fileinput
import os
import random
import shutil
import threading
import time

import tomlkit
from nacl.encoding import HexEncoder
from nacl.public import Box, PrivateKey, PublicKey

from sfkit.api import get_doc_ref_dict, update_firestore
from sfkit.utils import constants
from sfkit.utils.helper_functions import (
    condition_or_fail,
    install_go,
    run_command,
)
from sfkit.utils.sfgwas_helper_functions import (
    boot_sfkit_proxy,
    get_file_paths,
    post_process_results,
    run_sfprotocol_with_task_updates,
    to_float_int_or_bool,
    use_existing_config,
)
from sfkit.utils.tractor_helper_functions import (
    read_chrom_sizes,
    tractor_parameters,
    tractor_stream_prefixes,
)

# sfgwas protocols whose configGlobal.toml sfkit writes in full (see SFGWAS_GLOBAL_DEFAULTS)
SFGWAS_PROTOCOLS = ("gwas", "tractor")

# The settings sfkit writes into configGlobal.toml for SF-GWAS ("gwas") and SF-Tractor
# ("tractor") before applying the study's parameters, so that no run depends on what the
# config templates of the pinned sfgwas commit hold: some are test fixtures or debugging
# setups (e.g. debug = true, which reveals intermediate values, QC and PCA skipped, or
# cached results reused). Study parameters with these names override them, converted to
# the type of the default here. The values are SF-GWAS's production settings and the
# website's defaults.
SFGWAS_GLOBAL_DEFAULTS = {
    "hub_party_id": 1,
    "cov_all_ones": False,
    # quality control
    "skip_qc": False,
    "use_cached_qc": False,
    "imiss_ub": 1.0,
    "het_lb": 0.0,
    "het_ub": 0.1,
    "gmiss": 0.1,
    "maf_lb": 0.01,
    "hwe_ub": 28.374,
    "snp_dist_thres": 100000,
    # PCA
    "use_cached_pca": False,
    "use_cached_power_iter": False,
    "skip_power_iter": False,
    "restart_pca_from_iter": 0,
    "num_pcs_to_remove": 5,
    "iter_per_eigenval": 5,
    "num_oversampling": 10,
    "num_power_iters": 20,
    # association tests
    "use_cached_combined_q": False,
    "blocks_for_assoc_test": [],
    "use_eigen_cov_ortho": False,
    "use_high_prec_cov_ortho": False,
    # MPC
    "mpc_field_size": 256,
    "mpc_data_bits": 60,
    "mpc_frac_bits": 30,
}


def run_sfgwas_protocol(
    role: str, phase: str = "", demo: bool = False, cli_defined_params: dict = None, protocol: str = "gwas"
) -> None:
    """
    Run the sfgwas protocol
    :param role: 0, 1, 2, ...
    :param phase: "", "1", "2", "3"
    :param demo: True or False
    :param protocol: "gwas" for SF-GWAS, "tractor" for SF-Tractor (sfgwas's config/<protocol>)
    """
    if not (constants.IS_DOCKER or constants.IS_INSTALLED_VIA_SCRIPT):
        install_sfgwas()
    if not demo:
        generate_shared_keys(int(role))
        print("Begin updating config files")
        update_config_local(role, protocol, cli_defined_params=cli_defined_params)
        update_config_global(protocol)
    elif protocol == "tractor":
        update_config_local_demo(protocol)
    update_config_global_phase(phase, demo, protocol)
    if not (constants.IS_DOCKER or constants.IS_INSTALLED_VIA_SCRIPT):
        build_sfgwas()
    sync_with_other_vms(role, demo)
    start_sfgwas(role, demo, protocol)


def install_sfgwas() -> None:
    """
    Install sfgwas and its dependencies
    """
    update_firestore("update_firestore::task=Installing dependencies")
    print("Begin installing dependencies")

    plink2_download_link = (
        "https://s3.amazonaws.com/plink2-assets/plink2_linux_avx2_latest.zip"
    )
    plink2_zip_file = plink2_download_link.split("/")[-1]

    run_command(["sudo", "apt-get", "update", "-y"])
    run_command(
        ["sudo", "apt-get", "install", "wget", "git", "zip", "unzip", "snapd", "-y"]
    )

    install_go()

    run_command(["wget", "-nc", plink2_download_link])
    run_command(["sudo", "unzip", "-o", plink2_zip_file, "-d", "/usr/local/bin"])
    run_command(["pip3", "install", "numpy"])

    # make sure plink2 successfully installed
    condition_or_fail(
        os.path.isfile("/usr/local/bin/plink2"),
        "plink2 not installed (probably need to get new version)",
    )

    if os.path.isdir("lattigo"):
        print("lattigo already exists")
    else:
        print("Installing lattigo")
        run_command(["git", "clone", "https://github.com/hcholab/lattigo"])
        os.chdir("lattigo")
        run_command(["git", "switch", "lattigo_pca"])
        os.chdir("..")

    if os.path.isdir("mpc-core"):
        print("mpc-core already exists")
    else:
        print("Installing mpc-core")
        run_command(["git", "clone", "https://github.com/hhcho/mpc-core"])

    if os.path.isdir("sfgwas"):
        print("sfgwas already exists")
    else:
        print("Installing sfgwas")
        run_command(["git", "clone", "https://github.com/hcholab/sfgwas"])

    print("Finished installing dependencies")


def generate_shared_keys(role: int, skip_cp0: bool = False) -> None:
    """
    Generate shared keys for the sfgwas protocol
    :param role: 0, 1, 2, ...
    """
    doc_ref_dict: dict = get_doc_ref_dict()
    update_firestore("update_firestore::task=Generating cryptographic keys")
    print("Generating shared keys...")

    private_key_path = os.path.join(constants.SFKIT_DIR, "my_private_key.txt")
    with open(private_key_path, "r") as f:
        my_private_key = PrivateKey(f.readline().rstrip().encode(), encoder=HexEncoder)

    for i, other_username in enumerate(doc_ref_dict["participants"]):
        if i == role:
            continue
        if skip_cp0 and i == 0:
            continue
        other_public_key_str: str = doc_ref_dict["personal_parameters"][other_username][
            "PUBLIC_KEY"
        ]["value"]
        while not other_public_key_str:
            if i == 0:  # Broad/cp0
                print("Waiting for the Broad (CP0) to set up...")
            else:
                print(f"No public key found for {other_username}.  Waiting...")
            time.sleep(5)
            doc_ref_dict = get_doc_ref_dict()
            other_public_key_str = doc_ref_dict["personal_parameters"][other_username][
                "PUBLIC_KEY"
            ]["value"]
        other_public_key = PublicKey(other_public_key_str.encode(), encoder=HexEncoder)
        condition_or_fail(
            my_private_key != other_public_key,
            "Private and public keys must be different",
        )
        shared_key = Box(my_private_key, other_public_key).shared_key()
        shared_key_path = os.path.join(
            constants.SFKIT_DIR, f"shared_key_{min(role, i)}_{max(role, i)}.bin"
        )
        with open(shared_key_path, "wb") as f:
            f.write(shared_key)

    if skip_cp0:
        with open(os.path.join(constants.SFKIT_DIR, "shared_key_0_1.bin"), "wb") as f:
            f.write(constants.DUMMY_KEY_01)
        with open(os.path.join(constants.SFKIT_DIR, "shared_key_0_2.bin"), "wb") as f:
            f.write(constants.DUMMY_KEY_02)

    cp0: str = doc_ref_dict["participants"][0]
    random.seed(doc_ref_dict["personal_parameters"][cp0]["PUBLIC_KEY"]["value"])
    global_shared_key = random.getrandbits(256).to_bytes(32, "big")
    with open(os.path.join(constants.SFKIT_DIR, "shared_key_global.bin"), "wb") as f:
        f.write(global_shared_key)

    print(f"Shared keys generated and saved to {constants.SFKIT_DIR}.")


def update_config_local(role: str, protocol: str = "gwas", cli_defined_params: dict = None) -> None:
    """
    Update configLocal.Party{role}.toml
    :param role: 0, 1, 2, ...
    """
    doc_ref_dict: dict = get_doc_ref_dict()
    if uses_blocks_mode(doc_ref_dict, protocol):
        use_existing_config(role, doc_ref_dict)
        return

    config_file_path = f"{constants.EXECUTABLES_PREFIX}sfgwas/config/{protocol}/configLocal.Party{role}.toml"

    try:
        with open(config_file_path, "r") as f:
            data = tomlkit.parse(f.read())

    except FileNotFoundError:
        print(f"File {config_file_path} not found.")
        print("Creating it...")
        shutil.copyfile(
            f"{constants.EXECUTABLES_PREFIX}sfgwas/config/{protocol}/configLocal.Party2.toml",
            config_file_path,
        )
        with open(config_file_path, "r") as f:
            data = tomlkit.parse(f.read())

    if role != "0":
        update_data_file_paths(data, protocol)
    data["shared_keys_path"] = constants.SFKIT_DIR
    data["output_dir"] = f"out/party{role}"
    data["cache_dir"] = f"cache/party{role}"

    doc_ref_dict = get_doc_ref_dict()
    user_id: str = doc_ref_dict["participants"][int(role)]
    data["local_num_threads"] = int(
        doc_ref_dict["personal_parameters"][user_id]["NUM_CPUS"]["value"]
    )

    if cli_defined_params:
        for key, value in cli_defined_params.items():
            if key in data:
                data[key] = to_float_int_or_bool(value)

    # sfgwas divides the threads among this many blocks, so it must be at least 1
    data["assoc_num_blocks_parallel"] = max(1, int(data.get("local_num_threads", 16)) // 8)
    data["memory_limit"] = int(
        int(data.get("local_num_threads", 16)) * 8 * 1_000_000_000
    )

    with open(config_file_path, "w") as f:
        f.write(tomlkit.dumps(data))


def update_data_file_paths(data: dict, protocol: str = "gwas") -> None:
    geno_file_prefix, data_path = get_file_paths()

    data["geno_binary_file_prefix"] = f"{geno_file_prefix}"
    data["geno_block_size_file"] = f"{data_path}/chrom_sizes.txt"
    data["pheno_file"] = f"{data_path}/pheno.txt"
    data["covar_file"] = f"{data_path}/cov.txt"
    data["snp_position_file"] = f"{data_path}/snp_pos.txt"
    data["sample_keep_file"] = f"{data_path}/sample_keep.txt"
    data["snp_ids_file"] = f"{data_path}/snp_ids.txt"
    data["geno_count_file"] = f"{data_path}/all.gcount.transpose.bin"

    # one genotype block per line of chrom_sizes.txt: with pgen, block b is chromosome b + 1.
    # Only the data parties read blocks; CP0 gets the counts it needs from the hub party.
    chrom_sizes_file = f"{data_path}/chrom_sizes.txt"
    condition_or_fail(os.path.isfile(chrom_sizes_file), f"Could not find {chrom_sizes_file}")
    try:
        data["geno_num_blocks"] = len(read_chrom_sizes(chrom_sizes_file))
    except ValueError as e:
        condition_or_fail(False, str(e))

    if protocol == "tractor":
        for key, prefix in tractor_stream_prefixes(data_path).items():
            data[key] = prefix

    # don't need to return anything because data is a mutable object


def update_config_local_demo(protocol: str) -> None:
    """
    In demo mode all parties run in one place on the config templates; point their
    output and cache directories where post-processing looks for them
    """
    for role in range(3):
        config_file_path = f"{constants.EXECUTABLES_PREFIX}sfgwas/config/{protocol}/configLocal.Party{role}.toml"
        with open(config_file_path, "r") as f:
            data = tomlkit.parse(f.read())
        data["output_dir"] = f"out/party{role}"
        data["cache_dir"] = f"cache/party{role}"
        with open(config_file_path, "w") as f:
            f.write(tomlkit.dumps(data))


def uses_blocks_mode(doc_ref_dict: dict, protocol: str) -> bool:
    """Whether an SF-GWAS study runs on pre-split blocks with its own configs (not for Tractor)"""
    return protocol != "tractor" and constants.BLOCKS_MODE in doc_ref_dict["description"]


def update_config_global(protocol: str = "gwas", network_only: bool = False) -> None:
    """
    Update configGlobal.toml
    """
    print("Updating configGlobal.toml")
    doc_ref_dict: dict = get_doc_ref_dict()
    config_file_path = (
        f"{constants.EXECUTABLES_PREFIX}sfgwas/config/{protocol}/configGlobal.toml"
    )
    with open(config_file_path, "r") as f:
        data = tomlkit.parse(f.read())

    # Update the ip addresses and ports
    if "servers" not in data:
        data["servers"] = {}
    servers = data["servers"]
    for i, participant in enumerate(doc_ref_dict["participants"]):
        if f"party{i}" not in servers:
            servers[f"party{i}"] = {}
        party = servers[f"party{i}"]

        party["ipaddr"] = doc_ref_dict["personal_parameters"][participant][
            "IP_ADDRESS"
        ]["value"]

        ports: list = doc_ref_dict["personal_parameters"][participant]["PORTS"][
            "value"
        ].split(",")
        if "ports" not in party:
            party["ports"] = {}
        for j, port in enumerate(ports):
            if port != "null" and i != j:
                party["ports"][f"party{j}"] = port

    if not network_only and not uses_blocks_mode(doc_ref_dict, protocol):
        if protocol in SFGWAS_PROTOCOLS:
            for key, value in SFGWAS_GLOBAL_DEFAULTS.items():
                data[key] = copy.deepcopy(value)

        data["num_main_parties"] = len(doc_ref_dict["participants"]) - 1

        row_name = "num_rows" if protocol == "pca" else "num_inds"
        col_name = "num_columns" if protocol == "pca" else "num_snps"
        data[row_name] = []
        for i, participant in enumerate(doc_ref_dict["participants"]):
            data.get(row_name, []).append(
                int(
                    doc_ref_dict["personal_parameters"][participant]["NUM_INDS"][
                        "value"
                    ]
                )
            )
            print(f"{row_name} for {participant} is {data.get(row_name, [])[i]}")
            condition_or_fail(
                i == 0 or data.get(row_name, [])[i] > 0,
                f"{row_name} must be greater than 0",
            )
        # the study parameter has the config key's name: num_snps, or num_columns for PCA
        data[col_name] = int(doc_ref_dict["parameters"][col_name]["value"])
        print(f"{col_name} is {data[col_name]}")
        condition_or_fail(
            data.get(col_name, 0) > 0, f"{col_name} must be greater than 0"
        )

        # shared and advanced parameters
        pars = {**doc_ref_dict["parameters"], **doc_ref_dict["advanced_parameters"]}
        apply_study_parameters(data, protocol, pars)

    with open(config_file_path, "w") as f:
        f.write(tomlkit.dumps(data))


def apply_study_parameters(data: dict, protocol: str, pars: dict) -> None:
    """
    Set the config keys that have a study parameter's name to its value; for SF-GWAS and
    SF-Tractor, then set the settings sfkit always sets itself
    """
    for key, value in pars.items():
        if key in data:
            if protocol in SFGWAS_PROTOCOLS and key in SFGWAS_GLOBAL_DEFAULTS:
                data[key] = to_type_of(SFGWAS_GLOBAL_DEFAULTS[key], key, value["value"])
            else:
                data[key] = to_float_int_or_bool(value["value"])

    if protocol in SFGWAS_PROTOCOLS:
        update_fixed_sfgwas_settings(data, protocol, pars)


def update_fixed_sfgwas_settings(data: dict, protocol: str, pars: dict) -> None:
    """
    Settings of configGlobal.toml that sfkit always sets itself for SF-GWAS and SF-Tractor,
    after the study parameters
    """
    # debug = true makes sfgwas reveal intermediate values and write them to its cache
    data["debug"] = False
    # sfkit registers per-chromosome PGEN genotypes with precomputed genotype counts
    data["geno_file_format"] = "pgen"
    data["use_precomputed_geno_count"] = True
    data["skip_pca"] = int(data["num_pcs_to_remove"]) == 0
    data["use_tractor_phase_3"] = protocol == "tractor"

    num_covs = pars.get("num_covs", {}).get("value", "")
    condition_or_fail(num_covs != "", "num_covs is not set. Please set it and try again.")
    data["num_covs"] = to_type_of(0, "num_covs", num_covs)

    # each data party sets geno_num_blocks in its local config, from its chrom_sizes.txt;
    # sfgwas checks num_pheno against the phenotype file if it is set, so leave it out
    data.pop("geno_num_blocks", None)
    data.pop("num_pheno", None)

    if protocol == "tractor":
        try:
            labels, count_threshold, det_tol = tractor_parameters(pars)
        except ValueError as e:
            condition_or_fail(False, str(e))
        data["tractor_count_threshold"] = count_threshold
        data["tractor_det_tol"] = det_tol
        # not an sfgwas setting (sfgwas ignores it); post-processing names the result
        # columns from it: ancestry 0 (Tractor's anc0) first, ancestry 1 second
        data["tractor_ancestry_labels"] = labels


def to_type_of(default, key: str, value):
    """
    Convert a study parameter to the type of its default: sfgwas rejects, for instance, a
    float where it expects an integer.
    """
    parsed = to_float_int_or_bool(value)
    is_number = isinstance(parsed, (int, float)) and not isinstance(parsed, bool)
    if isinstance(default, list):
        items = [str(item).strip() for item in (parsed if isinstance(parsed, list) else str(value).split(","))]
        if all(item.isdigit() for item in items if item):
            return [int(item) for item in items if item]
    elif isinstance(default, bool):
        if isinstance(parsed, bool):
            return parsed
    elif isinstance(default, int):
        if is_number and float(parsed).is_integer():
            return int(parsed)
    elif isinstance(default, float):
        if is_number:
            return float(parsed)
    else:
        return parsed
    condition_or_fail(False, f"{key} must be of type {type(default).__name__}, but it is {value!r}")
    return default


def update_config_global_phase(phase: str, demo: bool, protocol: str = "gwas") -> None:
    """
    Update based on phase in configGlobal.toml
    :param phase: "1", "2", "3"
    """
    config_file_path = (
        f"{constants.EXECUTABLES_PREFIX}sfgwas/config/{protocol}/configGlobal.toml"
    )
    with open(config_file_path, "r") as f:
        data = tomlkit.parse(f.read())

    data["phase"] = phase
    if phase == "2":
        data["use_cached_qc"] = True
    elif phase == "3":
        data["use_cached_qc"] = True
        data["use_cached_pca"] = True

    # the Tractor demo runs on a fixture whose template skips PCA
    if demo and protocol == "gwas":
        data["num_power_iters"] = 2
        data["iter_per_eigenval"] = 2
        data["num_pcs_to_remove"] = 2

    with open(config_file_path, "w") as f:
        f.write(tomlkit.dumps(data))


def update_sfgwas_go(protocol: str = "gwas") -> None:
    """
    Update sfgwas.go
    """
    for line in fileinput.input(
        f"{constants.EXECUTABLES_PREFIX}sfgwas/sfgwas.go", inplace=True
    ):
        if "CONFIG_PATH = " in line:
            print(f'var CONFIG_PATH = "config/{protocol}"')
        else:
            print(line, end="")


def build_sfgwas() -> None:
    """
    build/compile sfgwas
    """
    update_firestore("update_firestore::task=Compiling code")
    print("Building sfgwas code")

    if "/usr/local/go/bin" not in os.environ["PATH"]:
        os.environ["PATH"] += f"{os.pathsep}/usr/local/go/bin"
    os.environ["HOME"] = os.path.expanduser("~")
    os.environ["GOCACHE"] = os.path.join(os.environ["HOME"], ".cache", "go-build")
    os.chdir("sfgwas")

    run_command(["go", "get", "-t", "github.com/hcholab/sfgwas"])
    run_command(["go", "build"])

    os.chdir("..")

    print("Finished building sfgwas code")


def sync_with_other_vms(role: str, demo: bool, skip_cp0: bool = False, stagger: int = 15) -> None:
    update_firestore("update_firestore::status=syncing up")
    update_firestore("update_firestore::task=Syncing up machines")
    print("Begin syncing up")

    if demo:
        print("Skipping sync for demo")
        return

    while True:
        doc_ref_dict: dict = get_doc_ref_dict()
        statuses: dict = doc_ref_dict["status"]
        if skip_cp0:
            statuses.pop("Broad", None)
        if all(status == "syncing up" for status in statuses.values()):
            break
        print("Waiting for all participants to sync up...")
        time.sleep(5)
    time.sleep(stagger * int(role))
    print("Finished syncing up")


def start_sfgwas(role: str, demo: bool = False, protocol: str = "gwas") -> None:
    """
    Start the actual sfgwas program
    :param role: 0, 1, 2, ...
    :param demo: True if running demo
    """
    update_firestore("update_firestore::task=Initiating Protocol")
    print("Begin SF-GWAS protocol")

    if constants.SFKIT_PROXY_ON:
        boot_sfkit_proxy(
            role,
            f"{constants.EXECUTABLES_PREFIX}sfgwas/config/{protocol}/configGlobal.toml",
        )

    cwd = os.getcwd()
    os.chdir(f"{constants.EXECUTABLES_PREFIX}sfgwas")

    if demo and (constants.IS_DOCKER or constants.IS_INSTALLED_VIA_SCRIPT):
        threads = []
        for r in range(3):
            thread = threading.Thread(
                target=run_sfprotocol_with_task_updates,
                args=(["sfgwas"], protocol, str(r)),
            )
            threads.append(thread)
            thread.start()

        for thread in threads:
            thread.join()
    elif demo:
        run_sfprotocol_with_task_updates(["bash", "run_example.sh"], protocol, role)
    elif constants.IS_DOCKER or constants.IS_INSTALLED_VIA_SCRIPT:
        run_sfprotocol_with_task_updates(["sfgwas"], protocol, role)
    else:
        run_sfprotocol_with_task_updates(["go", "run", "sfgwas.go"], protocol, role)

    os.chdir(cwd)

    print(f"Finished {protocol} protocol")

    if role == "0":
        update_firestore("update_firestore::status=Finished protocol!")
        return

    post_process_results(role, demo, protocol)
