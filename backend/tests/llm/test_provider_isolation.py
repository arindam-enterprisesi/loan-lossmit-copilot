"""CLAUDE.md rule 7: only backend/app/llm may import a model provider package or build a chat model.

app/agents may import ``langchain``, ``langchain_core`` and ``langgraph``, but gets its models from
``app.llm.models.get_model``.
"""

import re
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2] / "app"
LLM_DIR = APP_DIR / "llm"

PROVIDER_IMPORT = re.compile(
    r"^\s*(from|import)\s+(anthropic|openai|google\.genai|google\.generativeai|"
    r"langchain_(?!core\b)[a-z_]+|mistralai|cohere)\b",
    re.MULTILINE,
)


def test_no_provider_sdk_outside_llm_package() -> None:
    offenders = [
        str(path.relative_to(APP_DIR))
        for path in APP_DIR.rglob("*.py")
        if LLM_DIR not in path.parents and PROVIDER_IMPORT.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == [], f"provider SDK imported outside app/llm: {offenders}"


def test_the_provider_pattern_catches_provider_packages_and_allows_langchain_core() -> None:
    """Guards the test above against a pattern that matches nothing."""
    forbidden = [
        "from langchain_anthropic import ChatAnthropic",
        "from langchain_aws import ChatBedrockConverse",
        "import langchain_openai",
        "from langchain_google_genai import ChatGoogleGenerativeAI",
        "import anthropic",
        "from openai import AsyncOpenAI",
    ]
    allowed = [
        "from langchain_core.tools import tool",
        "from langchain.agents import create_agent",
        "from langchain.tools import ToolRuntime",
    ]
    assert all(PROVIDER_IMPORT.search(text) for text in forbidden)
    assert not any(PROVIDER_IMPORT.search(text) for text in allowed)


CHAT_MODEL_FACTORY = re.compile(
    r"^\s*(from\s+langchain\.chat_models\b|from\s+langchain\s+import\s+[^\n]*\bchat_models\b"
    r"|import\s+langchain\.chat_models\b)|\binit_chat_model\b",
    re.MULTILINE,
)


def test_init_chat_model_is_used_only_under_app_llm() -> None:
    """Agents get a model from app.llm.models.get_model; nothing else builds one."""
    offenders = [
        str(path.relative_to(APP_DIR))
        for path in APP_DIR.rglob("*.py")
        if LLM_DIR not in path.parents and CHAT_MODEL_FACTORY.search(path.read_text("utf-8"))
    ]
    assert offenders == [], f"init_chat_model used outside app/llm: {offenders}"


def test_models_module_does_build_chat_models() -> None:
    """Guards the test above against passing for the wrong reason."""
    assert CHAT_MODEL_FACTORY.search((LLM_DIR / "models.py").read_text("utf-8"))


LANGGRAPH_IMPORT = re.compile(r"^\s*(from|import)\s+langgraph\b", re.MULTILINE)
AGENTS_DIR = APP_DIR / "agents"


def test_langgraph_is_imported_only_by_the_agents_package() -> None:
    """The graph library orchestrates; it never calls a model (that is the gateway's job), so it
    belongs with the agents and nowhere else."""
    offenders = [
        str(path.relative_to(APP_DIR))
        for path in APP_DIR.rglob("*.py")
        if AGENTS_DIR not in path.parents
        and LANGGRAPH_IMPORT.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == [], f"langgraph imported outside app/agents: {offenders}"


def test_the_agents_package_does_use_langgraph() -> None:
    """Guards the test above against passing for the wrong reason (a wrong path or pattern)."""
    users = [
        p.name for p in AGENTS_DIR.rglob("*.py") if LANGGRAPH_IMPORT.search(p.read_text("utf-8"))
    ]
    assert users, "no file under app/agents imports langgraph"
    assert "checkpoint.py" in users


NEO4J_IMPORT = re.compile(r"^\s*(from|import)\s+neo4j\b", re.MULTILINE)
GRAPH_DIR = APP_DIR / "services" / "graph"


def test_the_neo4j_driver_is_imported_only_under_services_graph() -> None:
    """Neo4j holds a derived read-only copy of the guideline links; only this package talks to it,
    so the assistant (app/rag) works the same with it switched off."""
    offenders = [
        str(path.relative_to(APP_DIR))
        for path in APP_DIR.rglob("*.py")
        if GRAPH_DIR not in path.parents and NEO4J_IMPORT.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == [], f"neo4j imported outside app/services/graph: {offenders}"


def test_the_graph_package_does_use_the_driver() -> None:
    """Guards the test above against passing for the wrong reason."""
    users = [p.name for p in GRAPH_DIR.rglob("*.py") if NEO4J_IMPORT.search(p.read_text("utf-8"))]
    assert "driver.py" in users
