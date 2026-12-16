from app.core.config import ProviderName, Settings, Stage


def test_stage_defaults_to_default_provider(settings: Settings) -> None:
    assert settings.stage_target(Stage.ASSESS) == (ProviderName.OLLAMA, settings.ollama_chat_model)


def test_stage_override_with_model() -> None:
    s = Settings(_env_file=None, llm_stage_judge="anthropic:claude-opus-5-5")  # type: ignore[call-arg]
    assert s.stage_target(Stage.JUDGE) == (ProviderName.ANTHROPIC, "claude-opus-5-5")


def test_stage_override_provider_only_uses_provider_default() -> None:
    s = Settings(_env_file=None, llm_stage_assess="openai", openai_chat_model="m1")  # type: ignore[call-arg]
    assert s.stage_target(Stage.ASSESS) == (ProviderName.OPENAI, "m1")


def test_ollama_model_names_with_colons_survive() -> None:
    s = Settings(_env_file=None, llm_stage_classify="ollama:qwen2.5:7b")  # type: ignore[call-arg]
    assert s.stage_target(Stage.CLASSIFY) == (ProviderName.OLLAMA, "qwen2.5:7b")
