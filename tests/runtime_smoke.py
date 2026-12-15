#!/usr/bin/env python3
"""Small runtime/import and cross-container serialization check."""

from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import pickle
import sys
import tempfile
import time
from pathlib import Path


BASE_DISTRIBUTIONS = {
    "cloudpickle": "3.1.3",
    "numpy": "2.5.5",
    "pandas": "3.1.2",
    "scipy": "1.18.1",
    "scikit-learn": "1.10.0",
    "catboost": "1.2.10",
    "xgboost": "3.4.1",
    "lightgbm": "4.7.0",
    "imbalanced-learn": "0.14.2",
    "optuna": "5.1.0",
    "statsmodels": "0.15.0",
    "polars": "2.2.0",
    "pyarrow": "26.0.1",
    "torchaudio": "2.11.1",
    "accelerate": "1.16.0",
    "librosa": "1.0.1",
    "scikit-image": "0.26.0",
    "numba": "0.68.1",
    "matplotlib": "3.11.2",
    "seaborn": "0.13.2",
    "torch": "2.15.0",
    "torchvision": "0.29.2",
    "torchmetrics": "1.9.0",
    "transformers": "5.27.1",
    "timm": "1.0.32",
    "stable-baselines3": "2.9.2",
    "gymnasium": "1.4.0",
    "spacy": "3.8.21",
    "gensim": "4.4.0",
    "nltk": "3.10.4",
    "opencv-python-headless": "5.1.0.95",
    "Pillow": "13.0.0",
    "gdown": "6.5.2",
    "Unidecode": "1.4.0",
    "tornado": "6.6.2",
}

BASE_IMPORTS = (
    "cloudpickle",
    "numpy",
    "pandas",
    "scipy",
    "sklearn",
    "catboost",
    "xgboost",
    "lightgbm",
    "imblearn",
    "optuna",
    "statsmodels.api",
    "polars",
    "pyarrow",
    "torchaudio",
    "accelerate",
    "librosa",
    "skimage",
    "numba",
    "matplotlib",
    "seaborn",
    "torch",
    "torchvision",
    "torchmetrics",
    "transformers",
    "timm",
    "stable_baselines3",
    "gymnasium",
    "spacy",
    "gensim",
    "nltk",
    "cv2",
    "PIL",
    "gdown",
    "unidecode",
    "tornado",
)


def check_versions(expected: dict[str, str]) -> None:
    for distribution, version in expected.items():
        actual = importlib.metadata.version(distribution)
        assert actual == version, f"{distribution}: expected {version}, found {actual}"


def check_imports(notebook: bool = False) -> None:
    check_versions(BASE_DISTRIBUTIONS)
    for module in BASE_IMPORTS:
        importlib.import_module(module)

    assert importlib.metadata.version("nitro-contestant-runtime") == "1.3.0"
    assert importlib.util.find_spec("nitro_contestant_runtime") is None

    if notebook:
        check_versions(
            {
                "httpx": "0.29.0",
                "ipykernel": "7.4.0",
                "ipywidgets": "8.1.9",
                "jedi-language-server": "0.47.0",
                "jupyterlab": "4.7.0",
                "jupyterlab-colab": "0.2.0",
                "jupyterlab-lsp": "5.3.0",
                "notebook": "7.7.0",
                "nitro-ai-judge-cli": "3.2.1",
            }
        )
        for module in (
            "httpx",
            "ipykernel",
            "ipywidgets",
            "jedi_language_server",
            "jupyterlab",
            "jupyterlab_colab",
            "jupyterlab_lsp",
            "notebook",
            "nitro_ai_judge_cli",
        ):
            importlib.import_module(module)


def dump_payload(path: Path) -> None:
    import cloudpickle
    import numpy as np
    import torch
    from sklearn.linear_model import LogisticRegression

    features = np.array([[0.0], [1.0], [2.0], [3.0]])
    labels = np.array([0, 0, 1, 1])
    estimator = LogisticRegression(random_state=0).fit(features, labels)

    torch.manual_seed(0)
    module = torch.nn.Linear(1, 1)
    optimizer = torch.optim.SGD(module.parameters(), lr=0.1)
    train_x = torch.tensor([[0.0], [1.0], [2.0], [3.0]])
    train_y = torch.tensor([[0.0], [1.0], [2.0], [3.0]])
    for _ in range(3):
        optimizer.zero_grad()
        loss = torch.nn.functional.mse_loss(module(train_x), train_y)
        loss.backward()
        optimizer.step()

    payload = {
        "estimator": estimator,
        "estimator_expected": estimator.predict(features),
        "features": features,
        "torch_module": module,
        "torch_expected": module(train_x).detach(),
        "torch_input": train_x,
    }
    path.write_bytes(cloudpickle.dumps(payload, protocol=pickle.HIGHEST_PROTOCOL))


def load_payload(path: Path) -> None:
    import cloudpickle
    import numpy as np
    import torch

    payload = cloudpickle.loads(path.read_bytes())
    np.testing.assert_array_equal(
        payload["estimator"].predict(payload["features"]),
        payload["estimator_expected"],
    )
    torch.testing.assert_close(
        payload["torch_module"](payload["torch_input"]),
        payload["torch_expected"],
    )


def check_nsjail() -> None:
    import cloudpickle

    sys.path.insert(0, "/app")
    from sandbox import SandboxPaths, start_predictor

    with tempfile.TemporaryDirectory(prefix="nitro-nsjail-") as directory:
        root = Path(directory)
        workdir = root / "workdir"
        workdir.mkdir(mode=0o777)
        contestant_output = root / "contestant.pkl"
        contestant_output.write_bytes(cloudpickle.dumps(lambda data: b"echo:" + data))
        contestant_output.chmod(0o644)

        process = start_predictor(
            SandboxPaths(workdir=workdir, contestant_output=contestant_output),
            log_dir=root / "logs",
        )
        try:
            (workdir / "in").write_bytes(b"ready")
            (workdir / "in.ready").touch()
            deadline = time.monotonic() + 10
            while not (workdir / "out.ready").exists() and process.poll() is None:
                if time.monotonic() > deadline:
                    raise AssertionError("nsjail predictor did not answer")
                time.sleep(0.01)
            assert process.poll() is None, (root / "logs/sandbox.stderr.log").read_text()
            assert (workdir / "out").read_bytes() == b"echo:ready"
            (workdir / "done.signal").touch()
            assert process.wait(timeout=10) == 0
        finally:
            if process.poll() is None:
                process.kill()


def main() -> None:
    command = sys.argv[1]
    if command == "imports":
        check_imports(notebook=False)
    elif command == "notebook-imports":
        check_imports(notebook=True)
    elif command == "dump":
        dump_payload(Path(sys.argv[2]))
    elif command == "load":
        load_payload(Path(sys.argv[2]))
    elif command == "nsjail":
        check_nsjail()
    else:
        raise SystemExit(f"unknown command: {command}")


if __name__ == "__main__":
    main()
