"""Curated, pinned official model/runtime manifests and URL allowlist for local TTS installation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Literal
from urllib.parse import urlsplit

from .espeak_spec import ESPEAK_SUPPORTED_LANGUAGES
from .supertonic_spec import (
    SUPERTONIC_ALL_PINNED_FILES,
    SUPERTONIC_ALLOWED_LANGUAGES,
    SUPERTONIC_ENGINE_ID,
    SUPERTONIC_ENGINE_LABEL,
    SUPERTONIC_MODEL_SUBDIR,
    SUPERTONIC_REPO_ID,
    SUPERTONIC_REVISION,
    SUPERTONIC_SDK_PACKAGE,
)

ArchiveFormat = Literal["file", "tar.bz2", "msi"]

# Official initial manifest hosts (strict HTTPS only; never user-supplied).
ALLOWED_SOURCE_HOSTS: frozenset[str] = frozenset({
    "huggingface.co",
    "github.com",
})

# Official redirect/CDN hosts permitted when following HTTPS redirects from pinned manifest URLs.
ALLOWED_REDIRECT_EXACT_HOSTS: frozenset[str] = frozenset({
    "huggingface.co",
    "hf.co",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "codeload.github.com",
})

ALLOWED_REDIRECT_HOST_SUFFIXES: tuple[str, ...] = (
    ".huggingface.co",
    ".hf.co",
)

PYTORCH_CUDA_INDEX_URL = "https://download.pytorch.org/whl/cu128"


def is_allowed_download_url(url: str, *, allow_redirect_hosts: bool = False) -> bool:
    """Return True iff *url* is a clean HTTPS URL on an allowlisted official host."""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme != "https":
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    if host in ALLOWED_SOURCE_HOSTS:
        return True
    if not allow_redirect_hosts:
        return False
    if host in ALLOWED_REDIRECT_EXACT_HOSTS:
        return True
    return any(host.endswith(suffix) and len(host) > len(suffix) for suffix in ALLOWED_REDIRECT_HOST_SUFFIXES)


def _validate_rel_path(rel_path: str) -> str:
    cleaned = rel_path.strip()
    if not cleaned or cleaned.startswith("/") or "\\" in cleaned:
        raise ValueError(f"Invalid manifest relative path: {rel_path!r}")
    parts = PurePosixPath(cleaned).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"Unsafe manifest relative path: {rel_path!r}")
    return "/".join(parts)


def _validate_sha256(digest: str) -> str:
    cleaned = digest.strip().lower()
    if len(cleaned) != 64 or any(ch not in "0123456789abcdef" for ch in cleaned):
        raise ValueError(f"Invalid SHA256 digest in manifest: {digest!r}")
    return cleaned


def _validate_revision(revision: str) -> str:
    cleaned = revision.strip().lower()
    if len(cleaned) != 40 or any(ch not in "0123456789abcdef" for ch in cleaned):
        raise ValueError(f"Invalid pinned commit revision in manifest: {revision!r}")
    return cleaned


@dataclass(frozen=True)
class DownloadArtifact:
    """Single curated downloadable file or release archive with pinned size and SHA256."""

    rel_path: str
    url: str
    size_bytes: int
    sha256: str
    archive_format: ArchiveFormat = "file"

    def __post_init__(self) -> None:
        object.__setattr__(self, "rel_path", _validate_rel_path(self.rel_path))
        if not is_allowed_download_url(self.url, allow_redirect_hosts=False):
            raise ValueError(f"Manifest download URL is not on an allowlisted official host: {self.url!r}")
        if self.size_bytes <= 0:
            raise ValueError(f"Manifest artifact size must be positive: {self.size_bytes}")
        object.__setattr__(self, "sha256", _validate_sha256(self.sha256))


@dataclass(frozen=True)
class HfRepoManifest:
    """Pinned Hugging Face model repository snapshot."""

    repo_id: str
    revision: str
    files: tuple[DownloadArtifact, ...]

    def __post_init__(self) -> None:
        parts = self.repo_id.strip().split("/")
        if len(parts) != 2 or not all(parts):
            raise ValueError(f"Invalid Hugging Face repo_id: {self.repo_id!r}")
        object.__setattr__(self, "repo_id", f"{parts[0]}/{parts[1]}")
        object.__setattr__(self, "revision", _validate_revision(self.revision))
        if not self.files:
            raise ValueError(f"HfRepoManifest for {self.repo_id} must list at least one file")

    @property
    def cache_dir_name(self) -> str:
        org, name = self.repo_id.split("/", 1)
        return f"models--{org}--{name}"

    @property
    def total_bytes(self) -> int:
        return sum(item.size_bytes for item in self.files)


@dataclass(frozen=True)
class RuntimeRequirement:
    """Curated isolated worker venv requirements for an engine + device pair."""

    env_name: str
    required_imports: tuple[str, ...]
    required_packages_fs: tuple[str, ...]
    pip_steps: tuple[tuple[str, ...], ...]
    require_cuda_torch: bool = False
    require_cuda_ort: bool = False
    supported_python_versions: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class EngineDevicePlan:
    """Concrete install plan for one (engine, device) combination."""

    device: Literal["cpu", "cuda"]
    supported: bool
    runtime: RuntimeRequirement
    hf_repos: tuple[HfRepoManifest, ...] = ()
    direct_files: tuple[DownloadArtifact, ...] = ()
    archive: DownloadArtifact | None = None
    model_subdir: str = ""
    unsupported_reason: str = ""

    @property
    def estimated_bytes(self) -> int:
        total = sum(repo.total_bytes for repo in self.hf_repos)
        total += sum(item.size_bytes for item in self.direct_files)
        if self.archive is not None:
            total += self.archive.size_bytes
        return total


@dataclass(frozen=True)
class EngineSpec:
    """Curated local TTS engine metadata and device plans."""

    engine: str
    label: str
    summary: str
    languages: tuple[str, ...]
    supports_any_language: bool
    requires_hf_cache: bool
    requires_voice_presets: bool
    supported_devices: tuple[str, ...]
    source_label: str
    plans: dict[str, EngineDevicePlan]

    def to_public_dict(self) -> dict[str, Any]:
        default_plan = self.plans["cpu"]
        return {
            "engine": self.engine,
            "label": self.label,
            "summary": self.summary,
            "languages": list(self.languages),
            "supports_any_language": self.supports_any_language,
            "requires_hf_cache": self.requires_hf_cache,
            "requires_voice_presets": self.requires_voice_presets,
            "supported_devices": list(self.supported_devices),
            "source_label": self.source_label,
            "estimated_bytes": default_plan.estimated_bytes,
            "estimated_bytes_by_device": {
                dev: plan.estimated_bytes
                for dev, plan in self.plans.items()
                if plan.supported
            },
        }


def _hf_artifact(repo_id: str, revision: str, rel_path: str, size_bytes: int, sha256: str) -> DownloadArtifact:
    url = f"https://huggingface.co/{repo_id}/resolve/{revision}/{rel_path}"
    return DownloadArtifact(
        rel_path=rel_path,
        url=url,
        size_bytes=size_bytes,
        sha256=sha256,
        archive_format="file",
    )


# ---------------------------------------------------------------------------
# Pinned official repositories & revisions
# ---------------------------------------------------------------------------

VIENEU_REPO_ID = "pnnbao-ump/VieNeu-TTS-v3-Turbo"
VIENEU_REVISION = "61b85e3d937fbbacb387714180e8182823512523"

MOSS_ONNX_REPO_ID = "OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX"
MOSS_ONNX_REVISION = "ceff0d0749bfb3fa2d61149794ec6feef0d1e1ae"

MOSS_PYTORCH_REPO_ID = "OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano"
MOSS_PYTORCH_REVISION = "6aa02b01e445cc585582cf0ba480bc3ea6c8dd68"

OMNIVOICE_REPO_ID = "k2-fsa/OmniVoice"
OMNIVOICE_REVISION = "3fc979d1cd72492cd679c5ac2611e0d7ac047ba1"

KOKORO_ARCHIVE_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-multi-lang-v1_0.tar.bz2"
)
KOKORO_ARCHIVE_SIZE = 349_886_476
KOKORO_ARCHIVE_SHA256 = "60703707bc05ccd48d60e1eb723f38b07d6e474795a0b6a588d7220400e0f7a4"

ESPEAK_ARCHIVE_URL = (
    "https://github.com/espeak-ng/espeak-ng/releases/download/1.52.0/espeak-ng.msi"
)
ESPEAK_ARCHIVE_SIZE = 12_765_862
ESPEAK_ARCHIVE_SHA256 = "7f673c709ea5dd579d3b5ebb98688cc575328a6ab7438d2bc405b88cedaeafb9"

_VIENEU_CPU_MODEL_REPO = HfRepoManifest(
    repo_id=VIENEU_REPO_ID,
    revision=VIENEU_REVISION,
    files=(
        _hf_artifact(
            VIENEU_REPO_ID,
            VIENEU_REVISION,
            "config.json",
            1_553,
            "eee8e032cb936a60312f594a8156c086173a9c0255a545bd11a448f22a7c77ae",
        ),
        _hf_artifact(
            VIENEU_REPO_ID,
            VIENEU_REVISION,
            "onnx_update/config.json",
            2_152,
            "17d89d414ee302a82db7b330bf57b4cdf8541569392119c81f552178cafcb79b",
        ),
        _hf_artifact(
            VIENEU_REPO_ID,
            VIENEU_REVISION,
            "onnx_update/tokenizer.json",
            22_320,
            "6cc6bcbe380b8c37bd9f2514e37c5dfa3e00e122c6e3125dae5c4afe48e39158",
        ),
        _hf_artifact(
            VIENEU_REPO_ID,
            VIENEU_REVISION,
            "onnx_update/vieneu_acoustic_cached.onnx",
            7_207_223,
            "f631e3387c788c3d8b9a5ac5df94952af5bc4c4d1049ff8a751e76a246fff2d4",
        ),
        _hf_artifact(
            VIENEU_REPO_ID,
            VIENEU_REVISION,
            "onnx_update/vieneu_backbone_shared.data",
            415_319_040,
            "c7c072193db33d0542457e2612c7272c44c4279d1cafaf0aa4c379964911db2f",
        ),
        _hf_artifact(
            VIENEU_REPO_ID,
            VIENEU_REVISION,
            "onnx_update/vieneu_decode_step.onnx",
            306_134,
            "bedc379cea61ea5d616312750d95ad3924e055856662d19187a889a5edc24ceb",
        ),
        _hf_artifact(
            VIENEU_REPO_ID,
            VIENEU_REVISION,
            "onnx_update/vieneu_prefill.onnx",
            324_499,
            "27f8b064f6b57b5448e95d095f1959588c005d614678045c2b97ecccf3b7a0f7",
        ),
        _hf_artifact(
            VIENEU_REPO_ID,
            VIENEU_REVISION,
            "onnx_update/vieneu_v3_heads.npz",
            52_219_622,
            "fb22484baa424bbb775133a6e5f0d00d6299b2b256fbe3312a864b85b9aed01e",
        ),
    ),
)

_MOSS_ONNX_REPO = HfRepoManifest(
    repo_id=MOSS_ONNX_REPO_ID,
    revision=MOSS_ONNX_REVISION,
    files=(
        _hf_artifact(
            MOSS_ONNX_REPO_ID,
            MOSS_ONNX_REVISION,
            "codec_browser_onnx_meta.json",
            17_036,
            "3e291c883bb7d11ff2fe8e964e3e495519760358859f35c951254c7741592731",
        ),
        _hf_artifact(
            MOSS_ONNX_REPO_ID,
            MOSS_ONNX_REVISION,
            "moss_audio_tokenizer_decode_full.onnx",
            681_902,
            "0fbbafe3fd4afa2a019af5c5ced204af6e2d1db044fa40f021525d2aee95b4ac",
        ),
        _hf_artifact(
            MOSS_ONNX_REPO_ID,
            MOSS_ONNX_REVISION,
            "moss_audio_tokenizer_decode_shared.data",
            44_198_912,
            "e69d52e0f4e84ca27850557ee54face46632d3a5a16c89bd246c7c408466dcad",
        ),
        _hf_artifact(
            MOSS_ONNX_REPO_ID,
            MOSS_ONNX_REVISION,
            "moss_audio_tokenizer_decode_step.onnx",
            351_400,
            "9527c86a29e1837edec1f74db57d5eeaadb3a715af3382703566460afed25855",
        ),
        _hf_artifact(
            MOSS_ONNX_REPO_ID,
            MOSS_ONNX_REVISION,
            "moss_audio_tokenizer_encode.data",
            44_507_136,
            "aa751265b2bab2887eac224484546b194875aa7494b607115439b3dc6b228a2c",
        ),
        _hf_artifact(
            MOSS_ONNX_REPO_ID,
            MOSS_ONNX_REVISION,
            "moss_audio_tokenizer_encode.onnx",
            815_775,
            "eadea4a645abdcf98714c7aead122ee2ce7da6e080f9f80b977cd1ca8e19473a",
        ),
    ),
)

_VIENEU_CUDA_MODEL_REPO = HfRepoManifest(
    repo_id=VIENEU_REPO_ID,
    revision=VIENEU_REVISION,
    files=(
        _hf_artifact(
            VIENEU_REPO_ID,
            VIENEU_REVISION,
            "config.json",
            1_553,
            "eee8e032cb936a60312f594a8156c086173a9c0255a545bd11a448f22a7c77ae",
        ),
        _hf_artifact(
            VIENEU_REPO_ID,
            VIENEU_REVISION,
            "denoiser.onnx",
            42_661_414,
            "b7621953291cfe05e695a9c0ff4255aa2f93239fc17c26627e18b7b6b8f72f0b",
        ),
        _hf_artifact(
            VIENEU_REPO_ID,
            VIENEU_REVISION,
            "speaker_encoder.onnx",
            28_303_423,
            "a6ac6a63997761ae2997373e2ee1c47040854b4b759ea41ec48e4e42df0f4d73",
        ),
        _hf_artifact(
            VIENEU_REPO_ID,
            VIENEU_REVISION,
            "update/config.json",
            2_152,
            "a9f8d9c4b4736448ab355d1a98cfe48f5e39aecf2916c37b0806c228612e9a2d",
        ),
        _hf_artifact(
            VIENEU_REPO_ID,
            VIENEU_REVISION,
            "update/model.safetensors",
            247_974_928,
            "119003a9e121760d1c3b9b50bd675bfde8d5f3de2b12641cf97a17d3883a5da7",
        ),
        _hf_artifact(
            VIENEU_REPO_ID,
            VIENEU_REVISION,
            "update/special_tokens_map.json",
            1_108,
            "e7ad7c838b1e3c669a85e7caf940c01267e4d2448c99a14228e6d1708d7e99e6",
        ),
        _hf_artifact(
            VIENEU_REPO_ID,
            VIENEU_REVISION,
            "update/tokenizer.json",
            22_320,
            "6cc6bcbe380b8c37bd9f2514e37c5dfa3e00e122c6e3125dae5c4afe48e39158",
        ),
        _hf_artifact(
            VIENEU_REPO_ID,
            VIENEU_REVISION,
            "update/tokenizer_config.json",
            8_617,
            "92275a9c86820184aef42a27439b1aab4605d96a694a1cc6e23970c6152c3fa6",
        ),
    ),
)

_MOSS_PYTORCH_REPO = HfRepoManifest(
    repo_id=MOSS_PYTORCH_REPO_ID,
    revision=MOSS_PYTORCH_REVISION,
    files=(
        _hf_artifact(
            MOSS_PYTORCH_REPO_ID,
            MOSS_PYTORCH_REVISION,
            "__init__.py",
            52,
            "ed0b4910a5e53b1dfc3234cfcf96e2c6890d339f9134a3dfed8481d01b3768fd",
        ),
        _hf_artifact(
            MOSS_PYTORCH_REPO_ID,
            MOSS_PYTORCH_REVISION,
            "config.json",
            7_385,
            "b38892f8ba00efc18af2ad9eca999c7603f871548c2e7f99258cb1cefc70ee06",
        ),
        _hf_artifact(
            MOSS_PYTORCH_REPO_ID,
            MOSS_PYTORCH_REVISION,
            "configuration_moss_audio_tokenizer.py",
            19_249,
            "b2d67dc4581e70f4b69b2d7eccefe32581d0c5192fe4d97fe1830e94a255b8aa",
        ),
        _hf_artifact(
            MOSS_PYTORCH_REPO_ID,
            MOSS_PYTORCH_REVISION,
            "model-00001-of-00001.safetensors",
            87_922_568,
            "34d9880d805eecb21bde975202b1c256dbd0eb98c8680b9d3aeffd2bc6ac2f67",
        ),
        _hf_artifact(
            MOSS_PYTORCH_REPO_ID,
            MOSS_PYTORCH_REVISION,
            "model.safetensors.index.json",
            34_346,
            "2bf639e2c37c8502b1d0d92bf616b8108cb9975d42f587487a103682575b1d6d",
        ),
        _hf_artifact(
            MOSS_PYTORCH_REPO_ID,
            MOSS_PYTORCH_REVISION,
            "modeling_moss_audio_tokenizer.py",
            138_814,
            "b14af7c188944da5101adbd4aaa9c3617d66b83507f0efbd6eb416381a105930",
        ),
    ),
)

_OMNIVOICE_FILES: tuple[DownloadArtifact, ...] = (
    _hf_artifact(
        OMNIVOICE_REPO_ID,
        OMNIVOICE_REVISION,
        "config.json",
        2_238,
        "5e359117e13b420c5e0c925d4aba650d624767131f1d1746928f8b850d5dc372",
    ),
    _hf_artifact(
        OMNIVOICE_REPO_ID,
        OMNIVOICE_REVISION,
        "chat_template.jinja",
        4_168,
        "a55ee1b1660128b7098723e0abcd92caa0788061051c62d51cbe87d9cf1974d8",
    ),
    _hf_artifact(
        OMNIVOICE_REPO_ID,
        OMNIVOICE_REVISION,
        "tokenizer_config.json",
        533,
        "49f78845596a82bf15c83673794bdf9f76f812b11f60ab6a2239d9be65b00676",
    ),
    _hf_artifact(
        OMNIVOICE_REPO_ID,
        OMNIVOICE_REVISION,
        "tokenizer.json",
        11_423_986,
        "408f669b7e2b045fdf54201d815bd364e6667dbd845115da81239c40bc6dcfd1",
    ),
    _hf_artifact(
        OMNIVOICE_REPO_ID,
        OMNIVOICE_REVISION,
        "model.safetensors",
        2_450_344_112,
        "730839316de585f4c8298ec0e1712efc10fb19c6fa4e36eb741cb8d51ebcf6aa",
    ),
    _hf_artifact(
        OMNIVOICE_REPO_ID,
        OMNIVOICE_REVISION,
        "audio_tokenizer/config.json",
        2_531,
        "eefb20806f7104e77c9a5277c9df0f9bb8826b08eb1d4e8ab2b9829b6ef9fac1",
    ),
    _hf_artifact(
        OMNIVOICE_REPO_ID,
        OMNIVOICE_REVISION,
        "audio_tokenizer/preprocessor_config.json",
        206,
        "ae61eea88558608ee2fa86d2aec9fce8d99a5ff75d09cb7651ccce21ae1d9084",
    ),
    _hf_artifact(
        OMNIVOICE_REPO_ID,
        OMNIVOICE_REVISION,
        "audio_tokenizer/model.safetensors",
        805_665_628,
        "fe7c5e8785e0a05833e1bfc3e002ec7f55af21e306b2e7154a448c1f54ccfb0d",
    ),
)

_KOKORO_ARCHIVE = DownloadArtifact(
    rel_path="kokoro-multi-lang-v1_0.tar.bz2",
    url=KOKORO_ARCHIVE_URL,
    size_bytes=KOKORO_ARCHIVE_SIZE,
    sha256=KOKORO_ARCHIVE_SHA256,
    archive_format="tar.bz2",
)

_ESPEAK_ARCHIVE = DownloadArtifact(
    rel_path="espeak-ng-1.52.0-x64.msi",
    url=ESPEAK_ARCHIVE_URL,
    size_bytes=ESPEAK_ARCHIVE_SIZE,
    sha256=ESPEAK_ARCHIVE_SHA256,
    archive_format="msi",
)

_SUPERTONIC_FILES: tuple[DownloadArtifact, ...] = tuple(
    _hf_artifact(SUPERTONIC_REPO_ID, SUPERTONIC_REVISION, rel_path, size_bytes, sha256)
    for rel_path, size_bytes, sha256 in SUPERTONIC_ALL_PINNED_FILES
)


ENGINE_SPECS: dict[str, EngineSpec] = {
    "vieneu": EngineSpec(
        engine="vieneu",
        label="VieNeu v3 Turbo",
        summary=(
            "Bộ đọc tiếng Việt chuyên dụng kèm 25 giọng có sẵn, chạy ONNX trên CPU "
            "hoặc PyTorch trên GPU CUDA."
        ),
        languages=("vi",),
        supports_any_language=False,
        requires_hf_cache=True,
        requires_voice_presets=False,
        supported_devices=("cpu", "cuda"),
        source_label="Hugging Face (pnnbao-ump/VieNeu-TTS-v3-Turbo + OpenMOSS-Team)",
        plans={
            "cpu": EngineDevicePlan(
                device="cpu",
                supported=True,
                runtime=RuntimeRequirement(
                    env_name="venv",
                    required_imports=(
                        "vieneu",
                        "onnxruntime",
                        "tokenizers",
                        "huggingface_hub",
                        "numpy",
                        "soundfile",
                    ),
                    required_packages_fs=(
                        "vieneu",
                        "onnxruntime",
                        "tokenizers",
                        "huggingface_hub",
                        "numpy",
                    ),
                    pip_steps=(("vieneu==3.8.4",),),
                ),
                hf_repos=(_VIENEU_CPU_MODEL_REPO, _MOSS_ONNX_REPO),
            ),
            "cuda": EngineDevicePlan(
                device="cuda",
                supported=True,
                runtime=RuntimeRequirement(
                    env_name="venv",
                    required_imports=(
                        "vieneu",
                        "torch",
                        "transformers",
                        "safetensors",
                        "onnxruntime",
                        "huggingface_hub",
                        "numpy",
                        "soundfile",
                    ),
                    required_packages_fs=(
                        "vieneu",
                        "torch",
                        "transformers",
                        "safetensors",
                        "onnxruntime",
                        "huggingface_hub",
                    ),
                    pip_steps=(
                        ("--index-url", PYTORCH_CUDA_INDEX_URL, "torch==2.8.0", "torchaudio==2.8.0"),
                        ("vieneu[cuda]==3.8.4",),
                    ),
                    require_cuda_torch=True,
                    supported_python_versions=((3, 12), (3, 11), (3, 13)),
                ),
                hf_repos=(_VIENEU_CUDA_MODEL_REPO, _MOSS_PYTORCH_REPO),
            ),
        },
    ),
    "kokoro": EngineSpec(
        engine="kokoro",
        label="Kokoro (sherpa-onnx)",
        summary=(
            "Bộ đọc ONNX đa ngôn ngữ nhẹ (tiếng Anh và tiếng Trung) qua sherpa-onnx, "
            "đầy đủ dữ liệu phát âm và danh mục giọng nhúng."
        ),
        languages=("en-US", "en-GB", "zh"),
        supports_any_language=False,
        requires_hf_cache=False,
        requires_voice_presets=False,
        supported_devices=("cpu",),
        source_label="GitHub Releases (k2-fsa/sherpa-onnx kokoro-multi-lang-v1_0)",
        plans={
            "cpu": EngineDevicePlan(
                device="cpu",
                supported=True,
                runtime=RuntimeRequirement(
                    env_name="kokoro",
                    required_imports=("sherpa_onnx", "numpy"),
                    required_packages_fs=("sherpa_onnx", "numpy"),
                    pip_steps=(("sherpa-onnx==2.0.3", "numpy>=1.26,<3"),),
                ),
                archive=_KOKORO_ARCHIVE,
                model_subdir="Kokoro",
            ),
            "cuda": EngineDevicePlan(
                device="cuda",
                supported=False,
                runtime=RuntimeRequirement(
                    env_name="kokoro",
                    required_imports=("sherpa_onnx", "numpy"),
                    required_packages_fs=("sherpa_onnx", "numpy"),
                    pip_steps=(),
                    require_cuda_ort=True,
                ),
                archive=_KOKORO_ARCHIVE,
                model_subdir="Kokoro",
                unsupported_reason=(
                    "Gói cài tự động Kokoro hiện chỉ hỗ trợ thiết bị CPU. "
                    "Hãy chọn thiết bị CPU để cài đặt tự động hoặc tự cấu hình môi trường sherpa-onnx CUDA có sẵn."
                ),
            ),
        },
    ),
    "omnivoice": EngineSpec(
        engine="omnivoice",
        label="OmniVoice",
        summary=(
            "Bộ đọc đa ngôn ngữ hỗ trợ tiếng Việt qua giọng mẫu preset; "
            "cài đặt giữ nguyên toàn bộ thư mục giọng omnivoice-voices/."
        ),
        languages=("vi", "en", "zh", "ja", "ko", "fr", "de", "es", "it", "pt", "ru", "hi", "th", "id"),
        supports_any_language=True,
        requires_hf_cache=False,
        requires_voice_presets=True,
        supported_devices=("cpu", "cuda"),
        source_label="Hugging Face (k2-fsa/OmniVoice)",
        plans={
            "cpu": EngineDevicePlan(
                device="cpu",
                supported=True,
                runtime=RuntimeRequirement(
                    env_name="omnivoice",
                    required_imports=(
                        "omnivoice",
                        "torch",
                        "transformers",
                        "safetensors",
                        "soundfile",
                        "numpy",
                    ),
                    required_packages_fs=(
                        "omnivoice",
                        "torch",
                        "transformers",
                        "safetensors",
                        "soundfile",
                    ),
                    pip_steps=(("omnivoice==0.2.1",),),
                ),
                direct_files=_OMNIVOICE_FILES,
                model_subdir="OmniVoice",
            ),
            "cuda": EngineDevicePlan(
                device="cuda",
                supported=True,
                runtime=RuntimeRequirement(
                    env_name="omnivoice",
                    required_imports=(
                        "omnivoice",
                        "torch",
                        "transformers",
                        "safetensors",
                        "soundfile",
                        "numpy",
                    ),
                    required_packages_fs=(
                        "omnivoice",
                        "torch",
                        "transformers",
                        "safetensors",
                        "soundfile",
                    ),
                    pip_steps=(
                        ("--index-url", PYTORCH_CUDA_INDEX_URL, "torch==2.8.0", "torchaudio==2.8.0"),
                        ("omnivoice==0.2.1",),
                    ),
                    require_cuda_torch=True,
                    supported_python_versions=((3, 12), (3, 11), (3, 13)),
                ),
                direct_files=_OMNIVOICE_FILES,
                model_subdir="OmniVoice",
            ),
        },
    ),
    "espeak": EngineSpec(
        engine="espeak",
        label="eSpeak NG (Formant)",
        summary=(
            "Bộ đọc tổng hợp formant xác định không dùng diễn viên lồng tiếng "
            "(en-US, zh, ja, ko, fr, de, es, it, pt, ru, hi, th, id), chạy thuần CPU. "
            "Chất lượng âm thanh mang tính tổng hợp/máy móc; mã nguồn eSpeak NG phát hành theo "
            "GPL-3.0-or-later và chưa có miễn trừ bản quyền đầu ra rõ ràng từ thượng nguồn."
        ),
        languages=ESPEAK_SUPPORTED_LANGUAGES,
        supports_any_language=False,
        requires_hf_cache=False,
        requires_voice_presets=False,
        supported_devices=("cpu",),
        source_label="GitHub Releases (espeak-ng/espeak-ng 1.52.0 Windows x64 MSI)",
        plans={
            "cpu": EngineDevicePlan(
                device="cpu",
                supported=True,
                runtime=RuntimeRequirement(
                    env_name="espeak",
                    required_imports=("wave", "struct"),
                    required_packages_fs=(),
                    pip_steps=(),
                ),
                archive=_ESPEAK_ARCHIVE,
                model_subdir="eSpeakNG",
            ),
            "cuda": EngineDevicePlan(
                device="cuda",
                supported=False,
                runtime=RuntimeRequirement(
                    env_name="espeak",
                    required_imports=("wave", "struct"),
                    required_packages_fs=(),
                    pip_steps=(),
                ),
                archive=_ESPEAK_ARCHIVE,
                model_subdir="eSpeakNG",
                unsupported_reason=(
                    "eSpeak NG chỉ tổng hợp formant trên CPU và không hỗ trợ GPU CUDA. "
                    "Hãy chọn thiết bị CPU để cài đặt hoặc sử dụng."
                ),
            ),
        },
    ),
    SUPERTONIC_ENGINE_ID: EngineSpec(
        engine=SUPERTONIC_ENGINE_ID,
        label=SUPERTONIC_ENGINE_LABEL,
        summary=(
            "Bộ đọc nơ-ron ONNX ngoại tuyến chạy CPU cho tiếng Anh (en) kèm 10 giọng preset gốc "
            "(F1–F5, M1–M5; không hỗ trợ tiếng Trung). Phát hành theo giấy phép BigScience Open RAIL-M "
            "(Mục 6 không yêu cầu quyền với âm thanh đầu ra, tuân thủ Phụ lục A gồm công bố nội dung do máy "
            "tạo và cấm mạo danh/nhái giọng; không có bảo đảm pháp lý từ bên thứ ba)."
        ),
        languages=SUPERTONIC_ALLOWED_LANGUAGES,
        supports_any_language=False,
        requires_hf_cache=False,
        requires_voice_presets=False,
        supported_devices=("cpu",),
        source_label=f"Hugging Face ({SUPERTONIC_REPO_ID} ONNX, Open RAIL-M)",
        plans={
            "cpu": EngineDevicePlan(
                device="cpu",
                supported=True,
                runtime=RuntimeRequirement(
                    env_name="supertonic",
                    required_imports=("supertonic", "onnxruntime", "numpy", "soundfile"),
                    required_packages_fs=("supertonic", "onnxruntime", "numpy", "soundfile"),
                    pip_steps=((SUPERTONIC_SDK_PACKAGE,),),
                ),
                direct_files=_SUPERTONIC_FILES,
                model_subdir=SUPERTONIC_MODEL_SUBDIR,
            ),
            "cuda": EngineDevicePlan(
                device="cuda",
                supported=False,
                runtime=RuntimeRequirement(
                    env_name="supertonic",
                    required_imports=("supertonic", "onnxruntime", "numpy", "soundfile"),
                    required_packages_fs=("supertonic", "onnxruntime", "numpy", "soundfile"),
                    pip_steps=(),
                ),
                direct_files=_SUPERTONIC_FILES,
                model_subdir=SUPERTONIC_MODEL_SUBDIR,
                unsupported_reason=(
                    "Gói cài tự động Supertonic 3 (ONNX) hiện chỉ hỗ trợ thiết bị CPU. "
                    "Hãy chọn thiết bị CPU để cài đặt hoặc sử dụng."
                ),
            ),
        },
    ),
}

TTS_INSTALL_ENGINES: dict[str, dict[str, Any]] = {
    engine: spec.to_public_dict() for engine, spec in ENGINE_SPECS.items()
}
