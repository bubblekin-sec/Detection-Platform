"""Turning a model's Sigma draft into a rule of record: metadata the platform owns is set here, never by the model."""

import re
from collections.abc import Sequence
from datetime import date
from typing import Any

import yaml
from sigma.rule.base import SigmaYAMLLoader

from app.detection.sigma import parse_sigma

# Sigma's conventional key order, so stored and exported YAML reads naturally.
KEY_ORDER = [
    "title", "id", "status", "description", "references", "author", "date", "tags",
    "logsource", "detection", "falsepositives", "level",
]


IDENTITY_ERROR = "The rule must be a single YAML document (extra documents or duplicate keys found)."


def identity_error(parsed_rule, rule_id: str, sigma_yaml: str) -> str | None:
    """A rule is accepted only if its text is one plain document and its Sigma id is the platform's id. pySigma
    merges `action: global` documents into the next one and drops a trailing `action: reset`, so a multi-document
    text can parse as one rule; stored, it would skip id pinning and leak its template into an exported file."""
    if single_mapping(sigma_yaml) is None or str(parsed_rule.id) != rule_id:
        return IDENTITY_ERROR
    return None


def single_mapping(sigma_yaml: str) -> dict[str, Any] | None:
    """The text's only non-empty document, when it is a mapping with no Sigma `action` key; otherwise None."""
    try:
        documents = [doc for doc in yaml.load_all(sigma_yaml, Loader=SigmaYAMLLoader) if doc is not None]
    except yaml.YAMLError:
        return None
    if len(documents) != 1 or not isinstance(documents[0], dict) or "action" in documents[0]:
        return None
    return documents[0]


def pin_platform_fields(sigma_yaml: str, *, rule_id: str, reference_url: str) -> str:
    """For a reviewer's edit: keep their text as written, but the id stays the rule's id and the article stays
    in `references` (provenance). Rewrites the YAML only when one of those needs fixing. Text that is not exactly one
    mapping is returned unchanged for the validator to report.
    """
    try:
        documents = [doc for doc in yaml.load_all(sigma_yaml, Loader=SigmaYAMLLoader) if doc is not None]
    except yaml.YAMLError:
        return sigma_yaml
    if len(documents) != 1 or not isinstance(documents[0], dict):
        return sigma_yaml
    document = documents[0]
    references = document.get("references")
    references = list(references) if isinstance(references, list) else ([references] if references else [])
    if str(document.get("id", "")) == rule_id and reference_url in references:
        return sigma_yaml
    document["id"] = rule_id
    if reference_url not in references:
        document["references"] = [reference_url, *references]
    ordered: dict[str, Any] = {key: document[key] for key in KEY_ORDER if key in document}
    ordered.update({key: value for key, value in document.items() if key not in ordered})
    return yaml.safe_dump(ordered, sort_keys=False, allow_unicode=True, width=120)


ATTACK_TECHNIQUE_TAG = re.compile(r"^attack\.t\d{4}(\.\d{3})?$", re.IGNORECASE)


def finalize_sigma(
    sigma_yaml: str, *, rule_id: str, reference_url: str, today: date, techniques: Sequence[str] | None = None,
) -> str:
    """Set id, status, references and date on a single-rule draft. With `techniques` (checked ATT&CK ids), its
    `attack.tNNNN` tags become exactly those; other tags (tactics, cve, ...) are kept.

    Loads with pySigma's own loader (which rejects duplicate keys) and tolerates empty extra documents. Anything that
    is not exactly one mapping, or has duplicate keys, is returned unchanged so the validator reports it and the
    model gets a repair attempt: finalizing must never hide a problem by re-serializing it away.
    """
    try:
        documents = [doc for doc in yaml.load_all(sigma_yaml, Loader=SigmaYAMLLoader) if doc is not None]
    except yaml.YAMLError:
        return sigma_yaml
    if len(documents) != 1 or not isinstance(documents[0], dict):
        return sigma_yaml
    document = documents[0]
    document.pop("author", None)
    document.update(
        {"id": rule_id, "status": "experimental", "references": [reference_url], "date": today.isoformat()}
    )
    if techniques is not None:
        tags = document.get("tags") if isinstance(document.get("tags"), list) else []
        kept = [tag for tag in tags if not (isinstance(tag, str) and ATTACK_TECHNIQUE_TAG.match(tag))]
        document["tags"] = [f"attack.{technique.lower()}" for technique in dict.fromkeys(techniques)] + kept
        if not document["tags"]:
            del document["tags"]
    ordered: dict[str, Any] = {key: document[key] for key in KEY_ORDER if key in document}
    ordered.update({key: value for key, value in document.items() if key not in ordered})
    return yaml.safe_dump(ordered, sort_keys=False, allow_unicode=True, width=120)


def validate_draft(
    sigma_yaml: str, *, rule_id: str, reference_url: str, today: date, techniques: Sequence[str] | None = None,
):
    """A model's draft with the platform's metadata applied, its parsed rule (None when invalid) and the errors.
    Valid means it can be stored as the rule `rule_id` as it stands."""
    sigma = finalize_sigma(sigma_yaml, rule_id=rule_id, reference_url=reference_url, today=today, techniques=techniques)
    parsed = parse_sigma(sigma)
    if parsed.rule is not None and (mismatch := identity_error(parsed.rule, rule_id, sigma)):
        return sigma, None, [*parsed.errors, mismatch]
    return sigma, parsed.rule, parsed.errors
