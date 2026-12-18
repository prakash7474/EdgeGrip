"""M1 core contract tests: config, logging, exceptions, events, interfaces and
import boundaries."""

from __future__ import annotations

import ast
import io
import logging
import sys
from pathlib import Path

import pytest

from edgegrip.core import config as core_config
from edgegrip.core import events as core_events
from edgegrip.core import exceptions as core_exceptions
from edgegrip.core import interfaces as core_interfaces
from edgegrip.core.logging import (
    RedactingFilter,
    configure_logging,
    get_logger,
    is_sensitive_key,
    redact_text,
    redact_value,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = PROJECT_ROOT / "src" / "edgegrip"


# ------------------------------------------------------------------ config
def test_core_config_reads_typed_values():
    env = {
        "EG_TEXT": "  hello  ",
        "EG_INT": "7",
        "EG_FLOAT": "1.5",
        "EG_BOOL": "yes",
        "EG_FALSE": "off",
        "EG_CSV": " One, two ,,THREE ",
    }
    assert core_config.env_text("EG_TEXT", environ=env) == "hello"
    assert core_config.env_text("EG_MISSING", "fallback", environ=env) == "fallback"
    assert core_config.env_int("EG_INT", 1, environ=env) == 7
    assert core_config.env_float("EG_FLOAT", 0.0, environ=env) == 1.5
    assert core_config.env_bool("EG_BOOL", False, environ=env) is True
    assert core_config.env_bool("EG_FALSE", True, environ=env) is False
    assert core_config.env_csv("EG_CSV", ("default",), environ=env) == (
        "one",
        "two",
        "three",
    )


def test_core_config_rejects_invalid_values_and_bounds():
    assert core_config.require_env_text("EG_NAME", environ={"EG_NAME": "ok"}) == "ok"
    with pytest.raises(core_exceptions.ConfigurationError):
        core_config.require_env_text("EG_NAME", environ={})
    with pytest.raises(core_exceptions.ConfigurationError):
        core_config.env_int("EG_INT", 1, environ={"EG_INT": "abc"})
    with pytest.raises(core_exceptions.ConfigurationError):
        core_config.env_int("EG_INT", 1, environ={"EG_INT": "0"}, minimum=1)
    with pytest.raises(core_exceptions.ConfigurationError):
        core_config.env_float("EG_FLOAT", 1.0, environ={"EG_FLOAT": "3"}, maximum=2.0)
    with pytest.raises(core_exceptions.ConfigurationError):
        core_config.env_bool("EG_BOOL", False, environ={"EG_BOOL": "maybe"})


def test_core_config_paths_and_blank_defaults(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    assert core_config.env_path(
        "EG_PATH", "default.txt", environ={}, base_dir=root
    ) == root / "default.txt"
    assert core_config.env_path(
        "EG_PATH", "default.txt", environ={"EG_PATH": "nested/file.txt"}, base_dir=root
    ) == root / "nested" / "file.txt"
    absolute = tmp_path / "abs" / "file.txt"
    assert core_config.env_path(
        "EG_PATH", "default.txt", environ={"EG_PATH": str(absolute)}, base_dir=root
    ) == absolute
    assert core_config.env_text("EG_BLANK", "fallback", environ={"EG_BLANK": "  "}) == "fallback"


# -------------------------------------------------------------- exceptions
def test_core_exception_hierarchy_and_details():
    error = core_exceptions.EdgeGripError("boom", details={"code": 1})
    assert isinstance(error, Exception)
    assert error.message == "boom"
    assert error.to_dict() == {
        "error": "EdgeGripError",
        "message": "boom",
        "details": {"code": 1},
    }
    for cls in (
        core_exceptions.ConfigurationError,
        core_exceptions.ValidationError,
        core_exceptions.NotFoundError,
        core_exceptions.ConflictError,
        core_exceptions.PermissionDeniedError,
        core_exceptions.UnavailableError,
        core_exceptions.ExternalServiceError,
    ):
        assert issubclass(cls, core_exceptions.EdgeGripError)
        assert cls("x").details == {}


# ------------------------------------------------------------------ logging
def test_core_logging_namespace_and_redaction():
    assert get_logger("demo").name == "edgegrip.demo"
    assert get_logger("edgegrip.demo").name == "edgegrip.demo"
    assert get_logger().name == "edgegrip"

    assert redact_text("token=abc123 and abc123", ["abc123"]) == "token=*** and ***"
    assert is_sensitive_key("API_TOKEN") is True
    assert is_sensitive_key("max_tokens") is True
    assert is_sensitive_key("model_name") is False
    assert redact_value(
        {
            "api_key": "secret-value",
            "nested": {"token": "abc", "safe": "abc"},
            "items": ["abc", 3],
        },
        secrets=["abc"],
    ) == {
        "api_key": "***",
        "nested": {"token": "***", "safe": "***"},
        "items": ["***", 3],
    }

    record = logging.LogRecord(
        "edgegrip.test", logging.INFO, __file__, 1, "key=%s", ("abc123",), None
    )
    assert RedactingFilter(["abc123"]).filter(record) is True
    assert record.getMessage() == "key=***"
    assert record.args == ()


def test_core_logging_configure_stream():
    root = logging.getLogger("edgegrip")
    old_handlers = list(root.handlers)
    old_level = root.level
    old_propagate = root.propagate
    stream = io.StringIO()
    try:
        logger = configure_logging("INFO", stream=stream, force=True)
        logger.info("hello edgegrip")
        output = stream.getvalue()
        assert "edgegrip" in output
        assert "hello edgegrip" in output
    finally:
        for handler in list(root.handlers):
            root.removeHandler(handler)
            handler.close()
        for handler in old_handlers:
            root.addHandler(handler)
        root.setLevel(old_level)
        root.propagate = old_propagate


# ------------------------------------------------------------------- events
def test_core_event_contract_and_in_memory_bus():
    with pytest.raises(ValueError):
        core_events.DomainEvent("")

    bus = core_events.InMemoryEventBus(keep_history=True, max_history=2)
    seen: list[tuple[str, dict]] = []
    unsubscribe = bus.subscribe(
        "picked", lambda event: seen.append(("picked", event.to_dict()["payload"]))
    )
    bus.subscribe(core_events.WILDCARD, lambda event: seen.append(("any", {"name": event.name})))

    first = core_events.DomainEvent("picked", {"task": "t1"}, source="test")
    bus.publish(first)
    second = core_events.DomainEvent("other", {"task": "t2"})
    bus.publish(second)
    assert len(seen) == 3
    assert seen[0] == ("picked", {"task": "t1"})
    assert seen[1] == ("any", {"name": "picked"})
    assert seen[2] == ("any", {"name": "other"})
    assert bus.history() == (first, second)
    assert bus.history("picked") == (first,)
    assert bus.handler_count("picked") == 1

    unsubscribe()
    bus.publish(core_events.DomainEvent("picked", {"task": "t3"}))
    assert bus.handler_count("picked") == 0
    assert bus.history("picked")[-1].payload == {"task": "t3"}
    assert isinstance(bus, core_events.EventPublisher)
    assert isinstance(bus, core_events.EventBus)


# --------------------------------------------------------------- interfaces
class _FakeBackend:
    name = "fake"
    physics = False
    ground_truth = False

    def connect(self): ...
    def close(self): ...
    def reset(self): ...
    def get_joint_positions(self): return ()
    def command_joints(self, joints): ...
    def command_fingers(self, opening_m): ...
    def step(self, steps=1): ...
    def finger_contacts(self): return 0
    def object_height_near(self, x, y, tolerance_m=0.06): return None
    def render_frame(self): return None
    def scene(self): return {}
    def status(self): return {}


def test_core_backend_protocol_is_shared_and_structural():
    from edgegrip.robot_lab import backend

    assert backend.SimulationBackend is core_interfaces.SimulationBackend
    assert isinstance(_FakeBackend(), core_interfaces.SimulationBackend)
    assert not isinstance(object(), core_interfaces.SimulationBackend)


def test_core_provider_perception_and_storage_protocols():
    class FakeProvider:
        name = "p"
        endpoint = "http://127.0.0.1/predict"

        def health(self):
            return True

        def predict(self, jpeg_bytes, task_context=None):
            return None

    from edgegrip.providers.base import Provider, ProviderResult

    assert core_interfaces.ProviderAdapter in Provider.__mro__
    assert isinstance(FakeProvider(), core_interfaces.ProviderAdapter)
    assert ProviderResult(ok=True).ok is True

    class FakeDetector:
        def detect(self, image, prompts=None, **kwargs):
            return {"detections": []}

    assert isinstance(FakeDetector(), core_interfaces.PerceptionDetector)

    class FakeStorage:
        def __init__(self): self.data = {}
        def put(self, key, data): self.data[key] = data
        def get(self, key): return self.data[key]
        def exists(self, key): return key in self.data
        def delete(self, key): return self.data.pop(key, None) is not None

    class FakeRepository:
        def __init__(self): self.rows = {}
        def get(self, key): return self.rows.get(key)
        def list(self): return list(self.rows.values())
        def save(self, key, value): self.rows[key] = value
        def delete(self, key): return self.rows.pop(key, None) is not None

    class FakePublisher:
        def publish(self, message): ...

    assert isinstance(FakeStorage(), core_interfaces.ObjectStorage)
    assert isinstance(FakeRepository(), core_interfaces.Repository)
    assert isinstance(FakePublisher(), core_interfaces.MessagePublisher)


# ------------------------------------------------------- import boundaries
def _imported_top_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.add(node.module.split(".")[0])
    return modules


def _absolute_imports(path: Path) -> list[tuple[str, int]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append((alias.name, node.lineno))
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.append((node.module, node.lineno))
    return found


def _python_files(root: Path) -> list[Path]:
    return sorted(
        path for path in root.rglob("*.py") if "__pycache__" not in path.parts
    )


def test_core_imports_only_stdlib_and_itself():
    allowed_stdlib = set(sys.stdlib_module_names) | {"__future__"}
    bad: list[str] = []
    for path in _python_files(SRC_ROOT / "core"):
        for module in _imported_top_modules(path):
            if module == "edgegrip":
                continue
            if module not in allowed_stdlib:
                bad.append(f"{path.relative_to(PROJECT_ROOT)} imports {module}")
        for module, line in _absolute_imports(path):
            if module.startswith("edgegrip.") and not module.startswith("edgegrip.core"):
                bad.append(f"{path.relative_to(PROJECT_ROOT)}:{line} imports {module}")
    assert not bad, bad


def test_core_simulation_has_no_web_ui_or_domain_imports():
    forbidden = {
        "fastapi",
        "starlette",
        "uvicorn",
        "flask",
        "ui",
        "sqlite3",
        "paho",
        "requests",
    }
    bad: list[str] = []
    for path in _python_files(SRC_ROOT / "simulation"):
        rel = path.relative_to(PROJECT_ROOT)
        for module, line in _absolute_imports(path):
            top = module.split(".")[0]
            if top in forbidden:
                bad.append(f"{rel}:{line} imports {module}")
            elif top == "edgegrip" and not (
                module == "edgegrip.core" or module.startswith("edgegrip.core.")
            ):
                bad.append(f"{rel}:{line} imports {module}")
    assert not bad, bad


def test_core_fastapi_imports_do_not_spread_in_domain_packages():
    known = {"src/edgegrip/models/registry.py"}
    offenders: set[str] = set()
    for package in ("models", "decisions", "simulation"):
        for path in _python_files(SRC_ROOT / package):
            if any(
                module.split(".")[0] in {"fastapi", "starlette"}
                for module, _ in _absolute_imports(path)
            ):
                offenders.add(str(path.relative_to(PROJECT_ROOT)).replace("\\", "/"))
    assert offenders <= known, f"new FastAPI imports: {sorted(offenders - known)}"
