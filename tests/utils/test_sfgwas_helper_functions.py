import select
import subprocess
from io import BytesIO
from pathlib import Path
from typing import Callable, Generator
from unittest.mock import MagicMock, Mock

from pytest_mock import MockerFixture

from sfkit.utils import constants, sfgwas_helper_functions


def test_get_file_paths(tmp_path: Path):
    # Create a temporary data path file with sample content
    data_path_file = tmp_path / "data_path.txt"
    data_path_file.write_text("geno\npath/to/data\n")

    # Set the SFKIT_DIR constant to the temporary directory
    constants.SFKIT_DIR = str(tmp_path)

    # Call the function and check the return values
    geno_file_prefix, data_path = sfgwas_helper_functions.get_file_paths()
    assert geno_file_prefix == "geno"
    assert data_path == "path/to/data"


def test_use_existing_config(
    mocker: Callable[..., Generator[MockerFixture, None, None]]
):
    mocker.patch(
        "sfkit.utils.sfgwas_helper_functions.get_file_paths",
        return_value=("prefix", "/data/path"),
    )
    mocker.patch("sfkit.utils.sfgwas_helper_functions.move", return_value=None)

    doc_ref_dict = {"description": "usingblocks-config"}
    sfgwas_helper_functions.use_existing_config("1", doc_ref_dict)

    sfgwas_helper_functions.use_existing_config("0", doc_ref_dict)


def test_move(mocker: Callable[..., Generator[MockerFixture, None, None]]):
    mocker.patch("shutil.rmtree", return_value=None)
    mocker.patch("shutil.move", return_value=None)

    source = "source"
    destination = "destination"
    sfgwas_helper_functions.move(source, destination)


def test_run_sfprotocol_with_task_updates(
    mocker: Callable[..., Generator[MockerFixture, None, None]]
) -> None:
    mocker.patch("sfkit.utils.sfgwas_helper_functions.condition_or_fail")
    mocker.patch("sfkit.utils.sfgwas_helper_functions.update_firestore")
    mocker.patch("sfkit.utils.sfgwas_helper_functions.check_for_failure")
    mocker.patch("sfkit.utils.sfgwas_helper_functions.open")

    sfgwas_helper_functions.run_sfprotocol_with_task_updates(["true"], "SF-GWAS", "1")
    sfgwas_helper_functions.run_sfprotocol_with_task_updates(
        ["echo", "sfkit: hi"], "PCA", "1"
    )
    sfgwas_helper_functions.run_sfprotocol_with_task_updates(
        ["echo", "Output collectively decrypted and saved to"], "", "1"
    )

    mocker.patch(
        "sfkit.utils.sfgwas_helper_functions.select.select",
        side_effect=(
            [[BytesIO("Output collectively decrypted and saved to".encode())], [], []],
            [[], [], []],
            [[], [], []],
        ),
    )

    # sfgwas_helper_functions.run_sfprotocol_with_task_updates(
    #     'echo "Output collectively decrypted and saved to"; echo "hi"', "", "1"
    # )
    # sfgwas_helper_functions.run_sfprotocol_with_task_updates('echo "hi"', "", "1")


def test_run_sfprotocol_with_task_updates_protocol(mocker, tmp_path: Path, monkeypatch) -> None:
    # sfgwas reads config/<PROTOCOL>, and config/gwas without it
    monkeypatch.chdir(tmp_path)
    real_popen = subprocess.Popen
    popen = mocker.patch(
        "sfkit.utils.sfgwas_helper_functions.subprocess.Popen",
        side_effect=lambda *args, **kwargs: real_popen(["true"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True),
    )
    for protocol, expected in [("tractor", "tractor"), ("gwas", "gwas"), ("pca", "pca"), ("SF-GWAS", None)]:
        sfgwas_helper_functions.run_sfprotocol_with_task_updates(["sfgwas"], protocol, "2")
        env = popen.call_args.kwargs["env"]
        assert env.get("PROTOCOL") == expected
        assert env["PID"] == "2"


def test_run_sfprotocol_with_task_updates_force_quit(mocker, tmp_path: Path, monkeypatch) -> None:
    # after the force-quit marker a data party gets 30 s of silence before it is killed, but
    # CP0 keeps waiting: it prints the marker before the data parties sync with it to finish
    monkeypatch.chdir(tmp_path)
    mocker.patch("sfkit.utils.sfgwas_helper_functions.check_for_failure")
    # one line at a time, and alive after the last one: the runner reads a line per select()
    # and stops reading once the process has exited
    script = f"echo before; sleep 0.5; echo {constants.FORCE_QUIT_MAGIC}; sleep 0.5; echo after; sleep 0.5"
    real_popen, real_select = subprocess.Popen, select.select
    mocker.patch(
        "sfkit.utils.sfgwas_helper_functions.subprocess.Popen",
        side_effect=lambda *args, **kwargs: real_popen(["bash", "-c", script], **kwargs),
    )
    for role, timeout_after_marker in [("1", 30), ("2", 30), ("0", 86_400)]:
        timeouts = []
        mocker.patch(
            "sfkit.utils.sfgwas_helper_functions.select.select",
            side_effect=lambda r, w, x, timeout: timeouts.append(timeout) or real_select(r, w, x, timeout),
        )
        sfgwas_helper_functions.run_sfprotocol_with_task_updates(["sfgwas"], "tractor", role)
        assert timeouts[0] == 86_400
        assert timeouts[-1] == timeout_after_marker
        # the process ran to its end rather than being killed
        assert "after" in (tmp_path / f"stdout_party{role}.txt").read_text().split("\n")


def test_check_for_failure(mocker: Callable[..., Generator[MockerFixture, None, None]]):
    mocker.patch("sfkit.utils.sfgwas_helper_functions.condition_or_fail")

    command_list = ["my_command"]
    protocol = "my_protocol"
    process = Mock(spec=subprocess.Popen)
    stream = MagicMock(name="stderr")
    process.stderr = stream
    line = "my error message"

    sfgwas_helper_functions.check_for_failure(
        command_list, protocol, process, stream, line
    )

    sfgwas_helper_functions.check_for_failure(
        command_list, protocol, process, stream, "warning: my warning message"
    )


def test_post_process_results(
    mocker: Callable[..., Generator[MockerFixture, None, None]]
):
    # Mock external functions
    mocker.patch(
        "sfkit.utils.sfgwas_helper_functions.get_doc_ref_dict",
        return_value={
            "participants": {1: "user_id_1", 2: "user_id_2"},
            "personal_parameters": {
                "user_id_1": {
                    "RESULTS_PATH": {"value": "results_path_1"},
                    "SEND_RESULTS": {"value": "Yes"},
                },
                "user_id_2": {
                    "RESULTS_PATH": {"value": "results_path_2"},
                    "SEND_RESULTS": {"value": "Yes"},
                },
            },
        },
    )
    mocker.patch(
        "sfkit.utils.sfgwas_helper_functions.make_new_assoc_and_manhattan_plot"
    )
    mocker.patch("sfkit.utils.sfgwas_helper_functions.make_pca_plot")
    mocker.patch("sfkit.utils.sfgwas_helper_functions.copy_results_to_cloud_storage")
    mocker.patch("sfkit.utils.sfgwas_helper_functions.website_send_file")
    mocker.patch("sfkit.utils.sfgwas_helper_functions.update_firestore")
    mocker.patch("sfkit.utils.sfgwas_helper_functions.open")

    sfgwas_helper_functions.post_process_results("1", True, "SF-GWAS")
    sfgwas_helper_functions.post_process_results("1", True, "PCA")

    mocker.patch(
        "sfkit.utils.sfgwas_helper_functions.get_doc_ref_dict",
        return_value={
            "participants": {1: "user_id_1", 2: "user_id_2"},
            "personal_parameters": {
                "user_id_1": {
                    "RESULTS_PATH": {"value": ""},
                    "SEND_RESULTS": {"value": "Yes"},
                },
                "user_id_2": {
                    "RESULTS_PATH": {"value": ""},
                    "SEND_RESULTS": {"value": "Yes"},
                },
            },
        },
    )
    sfgwas_helper_functions.post_process_results("1", True, "Other")


def test_post_process_results_tractor(mocker, tmp_path: Path) -> None:
    mocker.patch("sfkit.utils.sfgwas_helper_functions.constants.EXECUTABLES_PREFIX", f"{tmp_path}/")
    out_dir = tmp_path / "sfgwas" / "out" / "party1"
    out_dir.mkdir(parents=True)
    doc_ref_dict = {
        "participants": ["Broad", "a@a.com"],
        "personal_parameters": {"a@a.com": {"RESULTS_PATH": {"value": "bucket/path"}, "SEND_RESULTS": {"value": "Yes"}}},
    }
    mocker.patch("sfkit.utils.sfgwas_helper_functions.get_doc_ref_dict", return_value=doc_ref_dict)

    def make_tractor_results(role: str) -> str:
        path = out_dir / "tractor_results.tsv"
        path.write_text("CHROM\tPOS\n")
        return str(path)

    make_results = mocker.patch(
        "sfkit.utils.sfgwas_helper_functions.make_tractor_results", side_effect=make_tractor_results
    )
    copy_to_cloud = mocker.patch("sfkit.utils.sfgwas_helper_functions.copy_results_to_cloud_storage")
    copy_to_out = mocker.patch("sfkit.utils.sfgwas_helper_functions.copy_to_out_folder")
    send_file = mocker.patch("sfkit.utils.sfgwas_helper_functions.website_send_file")
    update_firestore = mocker.patch("sfkit.utils.sfgwas_helper_functions.update_firestore")
    for name in ("make_new_assoc_and_manhattan_plot", "make_pca_plot"):
        mocker.patch(f"sfkit.utils.sfgwas_helper_functions.{name}")

    sfgwas_helper_functions.post_process_results("1", False, "tractor")

    make_results.assert_called_once_with("1")
    sfgwas_helper_functions.make_new_assoc_and_manhattan_plot.assert_not_called()
    # the combined table goes to the website; the whole output directory to storage and the out folder
    assert send_file.call_count == 1
    assert send_file.call_args.args[1] == "tractor_results.tsv"
    copy_to_cloud.assert_called_once_with("1", "bucket/path", f"{tmp_path}/sfgwas/out/party1")
    assert f"{tmp_path}/sfgwas/out/party1" in copy_to_out.call_args.args[0]
    update_firestore.assert_called_with("update_firestore::status=Finished protocol!")

    send_file.reset_mock()
    doc_ref_dict["personal_parameters"]["a@a.com"]["SEND_RESULTS"]["value"] = "No"
    sfgwas_helper_functions.post_process_results("1", False, "tractor")
    send_file.assert_not_called()


def test_make_pca_plot(
    tmp_path: Path, mocker: Callable[..., Generator[MockerFixture, None, None]]
):
    mocker.patch("numpy.loadtxt")
    mocker.patch("matplotlib.pyplot.scatter")
    mocker.patch("matplotlib.pyplot.xlabel")
    mocker.patch("matplotlib.pyplot.ylabel")
    mocker.patch("matplotlib.pyplot.savefig")

    # Call the function
    sfgwas_helper_functions.make_pca_plot("1")


def test_make_new_assoc_and_manhattan_plot(
    mocker: Callable[..., Generator[MockerFixture, None, None]]
):
    mocker.patch("sfkit.utils.sfgwas_helper_functions.postprocess_assoc")
    mocker.patch("sfkit.utils.sfgwas_helper_functions.plot_assoc")

    # Set up test data and call the function under test
    doc_ref_dict = {
        "personal_parameters": {
            "user1": {"NUM_INDS": {"value": "100"}},
            "user2": {"NUM_INDS": {"value": "200"}},
        },
        "parameters": {"num_covs": {"value": "3"}},
        "participants": ["user1", "user2"],
    }
    sfgwas_helper_functions.make_new_assoc_and_manhattan_plot(
        doc_ref_dict, demo=False, role="test"
    )
    sfgwas_helper_functions.make_new_assoc_and_manhattan_plot(
        doc_ref_dict, demo=True, role="test"
    )


def test_make_new_assoc_and_manhattan_plot_assoc_file(mocker, tmp_path: Path) -> None:
    mocker.patch("sfkit.utils.sfgwas_helper_functions.constants.EXECUTABLES_PREFIX", f"{tmp_path}/")
    postprocess = mocker.patch("sfkit.utils.sfgwas_helper_functions.postprocess_assoc")
    mocker.patch("sfkit.utils.sfgwas_helper_functions.plot_assoc")
    doc_ref_dict = {"parameters": {"num_covs": {"value": "2"}}}
    out_dir = tmp_path / "sfgwas" / "out" / "party1"
    out_dir.mkdir(parents=True)

    # sfgwas writes one assoc_<k>.txt per phenotype; the first one is post-processed
    sfgwas_helper_functions.make_new_assoc_and_manhattan_plot(doc_ref_dict, demo=True, role="1")
    assert postprocess.call_args.args[1] == f"{out_dir}/assoc_0.txt"

    # as is assoc.txt from sfgwas builds that wrote it
    (out_dir / "assoc.txt").write_text("0.1\n")
    sfgwas_helper_functions.make_new_assoc_and_manhattan_plot(doc_ref_dict, demo=True, role="1")
    assert postprocess.call_args.args[1] == f"{out_dir}/assoc.txt"


def test_to_float_int_or_bool():
    # Test conversion of boolean values
    assert sfgwas_helper_functions.to_float_int_or_bool("true") is True
    assert sfgwas_helper_functions.to_float_int_or_bool("false") is False

    # Test conversion of integer values
    assert sfgwas_helper_functions.to_float_int_or_bool("42") == 42
    assert sfgwas_helper_functions.to_float_int_or_bool("-123") == -123

    # Test conversion of float values
    assert sfgwas_helper_functions.to_float_int_or_bool("3.14") == 3.14
    assert sfgwas_helper_functions.to_float_int_or_bool("-0.5") == -0.5

    # Test conversion of non-numeric/non-boolean values
    assert sfgwas_helper_functions.to_float_int_or_bool("hello") == "hello"
    assert sfgwas_helper_functions.to_float_int_or_bool("") == ""

    # Test conversion of special numeric values
    assert sfgwas_helper_functions.to_float_int_or_bool("inf") == float("inf")
    assert sfgwas_helper_functions.to_float_int_or_bool("-inf") == float("-inf")
