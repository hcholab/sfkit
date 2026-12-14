import os
from typing import Optional, Tuple

import checksumdir

from sfkit.api import (
    get_doc_ref_dict,
    get_username,
    update_firestore,
    website_send_file,
)
from sfkit.encryption.mpc.encrypt_data import encrypt_data
from sfkit.utils import constants
from sfkit.utils.helper_functions import authenticate_user, condition_or_fail
from sfkit.utils.sfskat_protocol import (
    maf_label,
    parse_ancestries,
    parse_chromosomes,
    parse_covariate_columns,
    parse_global_max_maf,
    parse_list_param,
    prepared_dir,
)
from sfkit.utils.tractor_helper_functions import (
    CONVERTER as TRACTOR_CONVERTER,
    read_chrom_sizes,
    tractor_parameters,
    tractor_stream_file,
    tractor_stream_prefixes,
)


def register_data(
    geno_binary_file_prefix: str = "", data_path: str = "", **kwargs
) -> bool:
    """
    Register data with the server and validate that the data formatting looks correct.
    """
    authenticate_user()

    doc_ref_dict: dict = get_doc_ref_dict()

    if doc_ref_dict.get("demo"):
        print("No validation: using demo data!")
        update_firestore("update_firestore::status=validated data")
        return True

    username: str = get_username()
    role: str = str(doc_ref_dict["participants"].index(username))
    study_type: str = doc_ref_dict["study_type"]

    if role == "0":
        print("Skipping data registration for CP0")
        return

    validated = "validated" in doc_ref_dict["status"][username]
    if not validated:
        update_firestore("update_firestore::task=Validating Data Format")

        if study_type == "SF-GWAS":
            if constants.BLOCKS_MODE not in doc_ref_dict["description"]:
                geno_binary_file_prefix, data_path = validate_sfgwas(
                    doc_ref_dict, username, data_path, geno_binary_file_prefix
                )
        elif study_type == "SF-GWAS-LMM":
            geno_binary_file_prefix, data_path = validate_sfgwas_lmm(
                doc_ref_dict, username, data_path, geno_binary_file_prefix
            )
        elif study_type == "SF-GWAS-TRACTOR":
            geno_binary_file_prefix, data_path = validate_sftractor(
                doc_ref_dict, username, data_path, geno_binary_file_prefix
            )
        elif study_type == "MPC-GWAS":
            data_path = validate_mpcgwas(doc_ref_dict, username, data_path, role)
        elif study_type == "PCA":
            data_path = validate_pca(doc_ref_dict, username, data_path)
        elif study_type == "SF-RELATE":
            data_path = validate_sfrelate(doc_ref_dict, username, data_path, role)
        elif study_type == "Secure-DTI":
            data_path = validate_dti(doc_ref_dict, username, data_path, role)
        elif study_type == "SF-SKAT":
            data_path = validate_skat(doc_ref_dict, username, data_path, role)
        else:
            raise ValueError(f"Unknown study type: {study_type}")

        update_firestore("update_firestore::status=validated data")

        if study_type == "MPC-GWAS" and constants.BLOCKS_MODE not in doc_ref_dict["description"]:
            data_hash = checksumdir.dirhash(data_path, "sha1")
            update_firestore(f"update_firestore::DATA_HASH={data_hash}")

        with open(os.path.join(constants.SFKIT_DIR, "data_path.txt"), "w") as f:
            if study_type in ["SF-GWAS", "SF-GWAS-LMM", "SF-GWAS-TRACTOR"]:
                f.write(geno_binary_file_prefix + "\n")
            f.write(data_path + "\n")

        print("Successfully registered and validated data!")
    else:
        print("Data has already been validated; skipping validation step.")

    encrypt_mpcgwas(role, study_type)

    return True


def encrypt_mpcgwas(role: str, study_type: str) -> None:
    if study_type == "MPC-GWAS" and role in {"1", "2"}:
        print("Now encrypting data...")
        update_firestore("update_firestore::task=Encrypting data")
        try:
            encrypt_data()
        except Exception as e:
            condition_or_fail(False, f"encrypt_data::error={e}")


def validate_sfgwas(
    doc_ref_dict: dict, username: str, data_path: str, geno_binary_file_prefix: str
) -> Tuple[str, str]:
    geno_binary_file_prefix = validate_geno_binary_file_prefix(geno_binary_file_prefix)
    data_path = validate_data_path(data_path)

    if data_path == "demo" or (constants.IS_DOCKER and doc_ref_dict["demo"]):
        using_demo()

    num_inds_value = doc_ref_dict["personal_parameters"][username]["NUM_INDS"]["value"]
    num_snps_value = doc_ref_dict["parameters"]["num_snps"]["value"]

    if num_inds_value == "":
        condition_or_fail(False, "NUM_INDS is not set. Please set it and try again.")
    if num_snps_value == "":
        condition_or_fail(False, "num_snps is not set. Please set it and try again.")

    num_inds: int = validate_sfgwas_data(geno_binary_file_prefix, data_path)
    condition_or_fail(
        num_inds == int(num_inds_value),
        "NUM_INDS does not match the number of individuals in the data.",
    )
    num_snps: int = num_rows(os.path.join(data_path, "snp_ids.txt"))
    condition_or_fail(
        num_snps == int(num_snps_value),
        "num_snps does not match the number of SNPs in the data.",
    )
    print(f"Your data has {num_inds} individuals and {num_snps} SNPs.")

    return geno_binary_file_prefix, data_path


def validate_sftractor(
    doc_ref_dict: dict, username: str, data_path: str, geno_binary_file_prefix: str
) -> Tuple[str, str]:
    """
    Validate data for the SF-Tractor workflow (study type SF-GWAS-TRACTOR): everything
    validate_sfgwas checks, plus the Tractor parameters, the covariate count, a PGEN file
    set for every chromosome in chrom_sizes.txt, and the three Tractor streams of every
    genotype block (see sfkit/utils/tractor_helper_functions.py), which sfgwas reads
    as raw NUM_INDS x block-size matrices without any other check.
    """
    geno_binary_file_prefix, data_path = validate_sfgwas(
        doc_ref_dict, username, data_path, geno_binary_file_prefix
    )

    parameters = doc_ref_dict["parameters"]
    try:
        labels, _, _ = tractor_parameters(parameters)
    except ValueError as e:
        condition_or_fail(False, str(e))

    num_inds = int(doc_ref_dict["personal_parameters"][username]["NUM_INDS"]["value"])
    num_snps = int(parameters["num_snps"]["value"])
    num_covs_value = parameters.get("num_covs", {}).get("value", "")
    if num_covs_value == "":
        condition_or_fail(False, "num_covs is not set. Please set it and try again.")
    cov_columns = num_cols(os.path.join(data_path, "cov.txt"))
    condition_or_fail(
        cov_columns == int(num_covs_value),
        f"num_covs ({num_covs_value}) does not match the number of columns in cov.txt ({cov_columns})",
    )

    chrom_sizes_file = os.path.join(data_path, "chrom_sizes.txt")
    condition_or_fail(os.path.isfile(chrom_sizes_file), f"Could not find {chrom_sizes_file}")
    try:
        chrom_sizes = read_chrom_sizes(chrom_sizes_file)
    except ValueError as e:
        condition_or_fail(False, str(e))
    condition_or_fail(
        sum(chrom_sizes) == num_snps,
        f"The chromosome sizes in chrom_sizes.txt add up to {sum(chrom_sizes)} SNPs, but num_snps is {num_snps}",
    )

    # with PGEN genotypes, block b is chromosome b + 1
    stream_prefixes = tractor_stream_prefixes(data_path).values()
    for block, size in enumerate(chrom_sizes):
        for suffix in ["pgen", "pvar", "psam"]:
            geno_file = f"{geno_binary_file_prefix % (block + 1)}.{suffix}"
            condition_or_fail(os.path.isfile(geno_file), f"Could not find {geno_file} file.")
        for prefix in stream_prefixes:
            stream_file = tractor_stream_file(prefix, block)
            condition_or_fail(
                os.path.isfile(stream_file),
                f"Could not find {stream_file}; convert Tractor's output with {TRACTOR_CONVERTER}",
            )
            expected = num_inds * size
            actual = os.path.getsize(stream_file)
            condition_or_fail(
                actual == expected,
                f"{stream_file} has {actual} bytes, but should have NUM_INDS x SNPs in chromosome {block + 1} "
                f"= {num_inds} x {size} = {expected}",
            )

    print(
        f"Your Tractor data has {len(chrom_sizes)} chromosomes and {cov_columns} covariates; "
        f"ancestry 0 is {labels[0]} and ancestry 1 is {labels[1]}."
    )
    return geno_binary_file_prefix, data_path


def validate_sfgwas_lmm(
    doc_ref_dict: dict, username: str, data_path: str, geno_binary_file_prefix: str
) -> Tuple[str, str]:
    """
    Validate data for SF-GWAS-LMM workflow
    """
    geno_binary_file_prefix = validate_geno_binary_file_prefix(geno_binary_file_prefix)
    data_path = validate_data_path(data_path)

    if data_path == "demo" or (constants.IS_DOCKER and doc_ref_dict["demo"]):
        using_demo()

    num_inds_value = doc_ref_dict["personal_parameters"][username]["NUM_INDS"]["value"]
    num_snps_value = doc_ref_dict["parameters"]["num_snps"]["value"]

    if num_inds_value == "":
        condition_or_fail(False, "NUM_INDS is not set. Please set it and try again.")
    if num_snps_value == "":
        condition_or_fail(False, "num_snps is not set. Please set it and try again.")

    # Validate genotype files (supports both pgen and bed formats)
    has_pgen = os.path.isfile(geno_binary_file_prefix % 1 + ".pgen")
    has_bed = os.path.isfile(geno_binary_file_prefix % 1 + ".bed")

    condition_or_fail(
        has_pgen or has_bed,
        f"Could not find genotype files at {geno_binary_file_prefix % 1}.pgen/.bed",
    )

    if has_pgen:
        for suffix in ["pgen", "pvar", "psam"]:
            condition_or_fail(
                os.path.isfile(geno_binary_file_prefix % 1 + "." + suffix),
                f"Could not find {geno_binary_file_prefix % 1}.{suffix} file.",
            )
    else:
        for suffix in ["bed", "bim", "fam"]:
            condition_or_fail(
                os.path.isfile(geno_binary_file_prefix % 1 + "." + suffix),
                f"Could not find {geno_binary_file_prefix % 1}.{suffix} file.",
            )

    # Validate required text files
    rows: int = num_rows(os.path.join(data_path, "pheno.txt"))
    condition_or_fail(
        rows == num_rows(os.path.join(data_path, "cov.txt")),
        "pheno and cov have different number of rows",
    )
    condition_or_fail(
        rows == num_rows(os.path.join(data_path, "sample_keep.txt")),
        "pheno and sample_keep differ in num-rows",
    )

    # Validate NUM_INDS matches data
    condition_or_fail(
        rows == int(num_inds_value),
        "NUM_INDS does not match the number of individuals in the data.",
    )

    # Update NUM_INDS
    update_firestore(f"update_firestore::NUM_INDS={rows}")

    return geno_binary_file_prefix, data_path


def validate_mpcgwas(
    doc_ref_dict: dict, username: str, data_path: str, role: str
) -> str:
    data_path = validate_data_path(data_path)

    if data_path == "demo" or (constants.IS_DOCKER and doc_ref_dict["demo"]):
        using_demo()

    num_inds_value = doc_ref_dict["personal_parameters"][username]["NUM_INDS"]["value"]
    num_covs_value = doc_ref_dict["parameters"]["NUM_COVS"]["value"]

    if num_inds_value == "":
        condition_or_fail(False, "NUM_INDS is not set. Please set it and try again.")
    if num_covs_value == "":
        condition_or_fail(False, "NUM_COVS is not set. Please set it and try again.")

    num_inds, num_covs = validate_mpcgwas_data(data_path)
    condition_or_fail(
        num_inds == int(num_inds_value),
        "NUM_INDS does not match the number of individuals in the data.",
    )
    condition_or_fail(
        num_covs == int(num_covs_value),
        "NUM_COVS does not match the number of covariates in the data.",
    )

    print(f"Your data has {num_inds} individuals and {num_covs} covariates.")

    if role == "1":
        website_send_file(open(os.path.join(data_path, "pos.txt"), "r"), "pos.txt")

    return data_path


def validate_pca(doc_ref_dict: dict, username: str, data_path: str) -> str:
    data_path = validate_data_path(data_path)

    if data_path == "demo" or (constants.IS_DOCKER and doc_ref_dict["demo"]):
        using_demo()

    num_inds_value = doc_ref_dict["personal_parameters"][username]["NUM_INDS"]["value"]
    number_of_cols_value = doc_ref_dict["parameters"]["num_columns"]["value"]

    if num_inds_value == "":
        condition_or_fail(False, "NUM_INDS is not set. Please set it and try again.")
    if number_of_cols_value == "":
        condition_or_fail(False, "num_columns is not set. Please set it and try again.")

    number_of_rows: int = num_rows(os.path.join(data_path, "data.txt"))
    condition_or_fail(
        number_of_rows == int(num_inds_value),
        "NUM_INDS does not match the number of rows in the data.",
    )
    number_of_cols: int = num_cols(os.path.join(data_path, "data.txt"))
    condition_or_fail(
        number_of_cols == int(number_of_cols_value),
        "num_columns does not match the number of columns in the data.",
    )
    print(f"Your data has {number_of_rows} rows and {number_of_cols} columns.")

    return data_path


def validate_sfrelate(
    doc_ref_dict: dict, username: str, data_path: str, role: str
) -> str:
    if data_path == "demo" or (constants.IS_DOCKER and doc_ref_dict["demo"]):
        using_demo()

    data_path = validate_data_path(data_path)

    # TODO: validate the data for SF-RELATE
    return data_path


def validate_dti(doc_ref_dict: dict, username: str, data_path: str, role: str) -> str:
    data_path = validate_data_path(data_path)

    if data_path == "demo" or (constants.IS_DOCKER and doc_ref_dict["demo"]):
        using_demo()

    feature_rank_value = doc_ref_dict["parameters"]["FEATURE_RANK"]["value"]

    if feature_rank_value == "":
        condition_or_fail(
            False, "FEATURE_RANK is not set. Please set it and try again."
        )

    # feature_rank = validate_dti_data(data_path)
    # condition_or_fail(
    #     feature_rank == int(feature_rank_value),
    #     "FEATURE_RANK does not match the data.",
    # )

    # if role == "1":
    #     website_send_file(open(os.path.join(data_path, "pos.txt"), "r"), "pos.txt")

    return data_path


def validate_skat(
    doc_ref_dict: dict, username: str, data_path: str, role: str
) -> str:
    """
    Validate data for the SF-SKAT workflow.

    SF-SKAT does not run data preparation itself: data_path must be the `run_dir` in
    which `secure-rvas prepare --party 1` (Cohort A) or `secure-rvas prepare --party 2`
    (Cohort B, using Cohort A's public variant list) was run out-of-band (see
    https://github.com/swanhong/secure-skat), or a directory holding a copy of its
    `prepared/` tree. Only the files that `secure-rvas party` reads are checked.
    Results are written into data_path, so it must be writable.

    Only called for roles 1 (Cohort A) and 2 (Cohort B) -- role 0 (auxiliary)
    holds no data and never reaches this function.
    """
    data_path = validate_data_path(data_path)

    if data_path == "demo" or (constants.IS_DOCKER and doc_ref_dict["demo"]):
        using_demo()

    parameters = doc_ref_dict["parameters"]
    ancestries = parse_ancestries(parameters["ancestries"]["value"])
    chromosomes = parse_chromosomes(parameters["chromosomes"]["value"])
    num_phenotypes = len(parse_list_param(parameters["phenotype_columns"]["value"], []))
    covariate_columns = parse_covariate_columns(parameters)
    cohort = "A" if role == "1" else "B"
    prepared = prepared_dir(data_path, ancestries, chromosomes)

    condition_or_fail(
        len(set(covariate_columns)) == len(covariate_columns),
        "covariate_columns must not repeat a name",
    )
    try:
        global_max_maf = parse_global_max_maf(parameters.get("global_max_maf", {}).get("value"))
    except ValueError:
        global_max_maf = []
    condition_or_fail(
        bool(global_max_maf)
        and len(set(global_max_maf)) == len(global_max_maf)
        and all(0 < threshold <= 0.5 for threshold in global_max_maf),
        "global_max_maf must list distinct thresholds in (0, 0.5]",
    )

    for ancestry in ancestries:
        for chromosome in chromosomes:
            chr_dir = os.path.join(prepared, ancestry, f"chr{chromosome}")
            condition_or_fail(
                os.path.isdir(chr_dir),
                (
                    f"{chr_dir} is a broken link to {os.readlink(chr_dir)}"
                    if os.path.islink(chr_dir)
                    else f"Could not find {chr_dir}"
                ),
            )
            cohort_dir = os.path.join(chr_dir, cohort)
            genotype_dirs = ["geno", "private"] if role == "2" else ["geno"]
            for genotype_dir in genotype_dirs:
                condition_or_fail(
                    os.path.isdir(os.path.join(cohort_dir, genotype_dir)),
                    f"Could not find {cohort_dir}/{genotype_dir}",
                )
            genes_file = os.path.join(chr_dir, "genes.txt")
            block_sizes_file = os.path.join(chr_dir, "block_sizes.txt")
            for path in [genes_file, block_sizes_file]:
                condition_or_fail(os.path.isfile(path), f"Could not find {path}")
            condition_or_fail(
                num_rows(genes_file) == num_rows(block_sizes_file),
                f"genes.txt and block_sizes.txt in {chr_dir} have different number of rows",
            )
            # the site cohort's allele counts per gene, from which secure-rvas computes
            # each variant's minor allele frequency over both cohorts for global_max_maf
            count_files = ["allele_counts.txt", "private_allele_counts.txt"] if role == "2" else ["allele_counts.txt"]
            for count_file in count_files:
                path = os.path.join(cohort_dir, count_file)
                condition_or_fail(
                    os.path.isfile(path),
                    f"Could not find {path}; prepare the data again with the current secure-rvas",
                )
                condition_or_fail(
                    num_rows(path) == num_rows(genes_file),
                    f"{count_file} and genes.txt in {chr_dir} have different number of rows",
                )

        # secure-rvas reads the samples' covariates and phenotypes from the first
        # chromosome only, and reshapes them by the configured column counts, so a
        # mismatch would crash it or, worse, silently scramble the data
        cohort_dir = os.path.join(prepared, ancestry, f"chr{chromosomes[0]}", cohort)
        cov_file = os.path.join(cohort_dir, "cov.txt")
        pheno_file = os.path.join(cohort_dir, "pheno.txt")
        for path in [cov_file, pheno_file]:
            condition_or_fail(os.path.isfile(path), f"Could not find {path}")
        condition_or_fail(
            num_cols(cov_file) == len(covariate_columns),
            f"covariate_columns does not match the number of columns in {cov_file}",
        )
        condition_or_fail(
            num_cols(pheno_file) == num_phenotypes,
            f"phenotype_columns does not match the number of columns in {pheno_file}",
        )
        condition_or_fail(
            num_rows(cov_file) == num_rows(pheno_file),
            f"cov.txt and pheno.txt in {cohort_dir} have different number of rows",
        )
        # and the size of the site cohort the allele counts were taken from
        cohort_size_file = os.path.join(cohort_dir, "cohort_size.txt")
        condition_or_fail(os.path.isfile(cohort_size_file), f"Could not find {cohort_size_file}")
        with open(cohort_size_file) as f:
            condition_or_fail(
                f.read().strip().isdigit(),
                f"{cohort_size_file} must hold the number of samples in the cohort",
            )

        # secure-rvas only writes its results and metrics under data_path once the
        # whole protocol has finished, so make sure up front that it will be able to
        outputs = [os.path.join("secure", ancestry, maf_label(threshold)) for threshold in global_max_maf]
        for output in outputs + [os.path.join("metrics", ancestry)]:
            output_dir = os.path.join(data_path, output)
            while not os.path.isdir(output_dir):
                output_dir = os.path.dirname(output_dir)
            condition_or_fail(
                os.access(output_dir, os.W_OK),
                f"{output_dir} must be writable to store SF-SKAT results",
            )

    return data_path


def validate_geno_binary_file_prefix(geno_binary_file_prefix: str) -> str:
    if not geno_binary_file_prefix:
        if constants.IS_DOCKER and os.path.exists("/data/geno"):
            geno_binary_file_prefix = "/data/geno/ch%d"
            print(
                f"Using default geno_binary_file_prefix for docker: {geno_binary_file_prefix}"
            )
        else:
            geno_binary_file_prefix = input(
                "Enter absolute path to geno binary file prefix (e.g. '/home/username/for_sfgwas/geno/ch%d'): "
            )  # sourcery skip: remove-redundant-fstring
    if geno_binary_file_prefix != "demo" and not os.path.isabs(geno_binary_file_prefix):
        print("I need an ABSOLUTE path for the geno_binary_file_prefix.")
        exit(1)
    return geno_binary_file_prefix


def validate_data_path(data_path: str) -> str:
    if not data_path:
        if constants.IS_DOCKER and os.path.exists("/data"):
            data_path = "/data"
            print(f"Using default data_path for docker: {data_path}")
        else:
            data_path = input(
                "Enter the (absolute) path to your data files (e.g. /home/username/for_sfgwas): "
            )
    if data_path != "demo" and not os.path.isabs(data_path):
        print("I need an ABSOLUTE path for the data_path.")
        exit(1)
    return data_path


def validate_sfgwas_data(geno_binary_file_prefix: str, data_path: str) -> int:
    for suffix in ["pgen", "pvar", "psam"]:
        condition_or_fail(
            os.path.isfile(geno_binary_file_prefix % 1 + "." + suffix),
            f"Could not find {geno_binary_file_prefix % 1}.{suffix} file.",
        )

    rows: int = num_rows(os.path.join(data_path, "pheno.txt"))
    condition_or_fail(
        rows == num_rows(os.path.join(data_path, "cov.txt")),
        "pheno and cov have different number of rows",
    )
    condition_or_fail(
        rows == num_rows(os.path.join(data_path, "sample_keep.txt")),
        "pheno and sample_keep differ in num-rows",
    )

    duplicate_line = find_duplicate_line(os.path.join(data_path, "snp_ids.txt"))
    condition_or_fail(
        duplicate_line is None, f"snp_ids.txt has duplicate line: {duplicate_line}"
    )

    return rows


def validate_mpcgwas_data(data_path: str) -> Tuple[int, int]:
    rows = num_rows(os.path.join(data_path, "cov.txt"))
    condition_or_fail(
        rows == num_rows(os.path.join(data_path, "geno.txt")),
        "cov and geno have different number of rows",
    )
    condition_or_fail(
        rows == num_rows(os.path.join(data_path, "pheno.txt")),
        "cov and pheno have different number of rows",
    )
    num_covs = num_cols(os.path.join(data_path, "cov.txt"))

    duplicate_line = find_duplicate_line(os.path.join(data_path, "pos.txt"))
    condition_or_fail(
        duplicate_line is None, f"pos.txt has duplicate line: {duplicate_line}"
    )

    return rows, num_covs


def num_rows(file_path: str) -> int:
    return sum(1 for _ in open(file_path))


def num_cols(file_path: str) -> int:
    return len(open(file_path).readline().split())


def using_demo() -> None:
    update_firestore("update_firestore::status=validated data")
    print("Using demo data!")
    print("Successfully registered and validated data!")
    exit(0)


def find_duplicate_line(filename: str) -> Optional[str]:
    with open(filename, "r") as file:
        prev_line = None
        for line in file:
            if prev_line and line.strip() == prev_line.strip():
                return prev_line.strip()
            prev_line = line
    return None
