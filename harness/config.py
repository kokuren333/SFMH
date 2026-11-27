"""Read the single public TOML configuration without implicit defaults."""

from pathlib import Path
import tomllib


class ConfigError(ValueError):
    """The configuration is incomplete or violates role independence."""


ROLES = (
    "research", "extract", "classify", "write", "review_write",
    "review_research", "second_extract",
)
TYPE_IDS = ("cq", "disease", "drug", "criteria", "test", "paper", "daily", "term")

# Shape only: operational defaults belong exclusively to config/sfmh.toml.
_SHAPE = {
    "site": {"url": str, "base_path": str, "noindex": bool, "build": {
        "repo_dir": str, "author_name": str, "author_email": str,
        "site_title": str, "lang": str,
    }},
    "jobs": {"max_parallel": int, "retry_limit": int},
    "lanes": {
        "standard_reserved_slots": int, "interactive_reserved_slots": int,
        "aging_minutes": int, "aging_promotion_lanes": int,
        "batch_max_slots": int, "batch_yields_to": [str],
        "L1": {"types": [str], "job_kinds": [str], "priority": int},
        "L2": {"types": [str], "includes_provisional_types": bool, "priority": int},
        "L3": {"job_kinds": [str], "priority": int},
        "L4": {"job_kinds": [str], "priority": int},
    },
    "models": {
        "max_parallel": int, "max_parallel_per_job": int,
        "schema_regeneration_limit": int, "families": dict,
        "timeouts": {"call_seconds": int},
        "roles": {role: str for role in ROLES},
    },
    "research": {
        "max_s5_s3_returns": int, "guideline_old_after_years": int,
        "correction_budget_type": str,
    },
    "budgets": {type_id: {
        "searches": [int], "fetches": [int],
        "harm_percent": int, "harm_scope": str,
    } for type_id in TYPE_IDS},
    "quality": {
        "gate_repair_limit": int, "review_advice_return_limit": int,
        "snippet_quote_max_chars": int,
    },
    "types": {"provisional_promotion_uses": int},
    "batch": {
        "max_items": int, "stop_usage_percent": int,
        "stop_on_model_limit_error": bool, "approval_required": bool,
        "approval_timeout_hours": int,
    },
    "sizes": {
        "article_top_kb": int, "index_shard_kb": int,
        "home_initial_kb": int, "site_mb": int, "site_article_count": int,
        "incremental_build_seconds": int, "full_build_seconds": int,
        "benchmark_article_counts": [int], "pixel_art_total_kb": int,
    },
    "related": {
        "max_per_article": int, "max_per_kind": int, "protected_kinds": [str],
        "weights": {key: int for key in (
            "contrast", "successor", "prerequisite", "shared_source",
            "shared_disease", "shared_drug", "shared_concept",
        )},
    },
    "local_graph": {
        "hops": [int], "viewport_width_px": int, "max_nodes": int,
        "min_label_px": int, "min_tap_target_px": int,
        "min_sample_articles": int, "allow_label_overlap": bool,
        "allow_horizontal_scroll": bool, "fallback": str,
    },
    "fetch": {
        "user_agent": str, "per_host_interval_seconds": int, "timeout_seconds": int,
        "retries": int, "max_bytes": int, "ncbi_tool": str,
    },
    "colors": {**{key: str for key in (
        "background", "surface", "text", "primary", "soft_surface", "warning",
    )}, "min_text_contrast": float, "min_ui_contrast": float},
}


def _check_shape(value, shape, path="config"):
    if isinstance(shape, dict):
        if not isinstance(value, dict):
            raise ConfigError(f"{path}: expected a table")
        for key, child in shape.items():
            if key not in value:
                raise ConfigError(f"{path}.{key}: missing required key")
            _check_shape(value[key], child, f"{path}.{key}")
    elif isinstance(shape, list):
        if not isinstance(value, list) or not value:
            raise ConfigError(f"{path}: expected a nonempty array")
        for index, item in enumerate(value):
            _check_shape(item, shape[0], f"{path}[{index}]")
    elif type(value) is not shape:
        raise ConfigError(f"{path}: expected {shape.__name__}")
    elif shape is str and not value.strip():
        raise ConfigError(f"{path}: must not be empty")
    elif shape is int and value < 0:
        raise ConfigError(f"{path}: must not be negative")


def load_config(path: str | Path) -> dict:
    """Load TOML, reject missing keys and dependent author/reviewer families."""
    try:
        with Path(path).open("rb") as stream:
            config = tomllib.load(stream)
    except (OSError, ValueError) as exc:
        # Never echo source lines: a malformed file could contain a secret.
        raise ConfigError("Unable to read a valid UTF-8 TOML configuration") from exc
    _check_shape(config, _SHAPE)

    models = config["models"]
    families = models["families"]
    for alias, model in families.items():
        _check_shape(model, {"family": str, "model_id": str, "runner": str},
                     f"config.models.families.{alias}")
    role_families = {}
    for role, alias in models["roles"].items():
        if alias not in families:
            raise ConfigError(f"models.roles.{role}: undefined model alias")
        role_families[role] = families[alias]["family"].strip().casefold()
    for author, reviewer in (
        ("write", "review_write"), ("research", "review_research"),
        ("extract", "review_research"), ("extract", "second_extract"),
    ):
        if role_families[author] == role_families[reviewer]:
            raise ConfigError(f"{author} and {reviewer} must use different families")

    for type_id, budget in config["budgets"].items():
        _check_shape(budget, _SHAPE["budgets"]["cq"], f"budgets.{type_id}")
        for field in ("searches", "fetches"):
            bounds = budget[field]
            if len(bounds) != 2 or not 0 < bounds[0] <= bounds[1]:
                raise ConfigError(f"budgets.{type_id}.{field}: invalid range")
        if not 0 <= budget["harm_percent"] <= 100:
            raise ConfigError(f"budgets.{type_id}.harm_percent: invalid percentage")
        if budget["harm_scope"] not in {"always", "intervention_only", "not_applicable"}:
            raise ConfigError(f"budgets.{type_id}.harm_scope: invalid scope")
        if budget["harm_scope"] == "not_applicable" and budget["harm_percent"] != 0:
            raise ConfigError(f"budgets.{type_id}: inapplicable harm must reserve zero")
    if config["research"]["correction_budget_type"] not in config["budgets"]:
        raise ConfigError("research.correction_budget_type: undefined budget")
    if not 0 < config["batch"]["stop_usage_percent"] <= 100:
        raise ConfigError("batch.stop_usage_percent: invalid percentage")
    return config
