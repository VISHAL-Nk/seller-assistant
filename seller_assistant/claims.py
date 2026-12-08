"""Second pass: find and remove claims the seller never made."""
from __future__ import annotations

from typing import Any

from loguru import logger

from . import llm
from .config import Settings
from .prompts import CLAIMS_PROMPT, CLAIMS_SCHEMA, CLAIMS_SYSTEM
from .validate import CleanListing, remove_passage, visible_text


async def check_claims(client: Any, settings: Settings, listing: CleanListing, *, name: str,
                       features: str | None) -> bool:
    """Edits the listing in place. Returns False when the check itself couldn't run."""
    prompt = CLAIMS_PROMPT.format(name=name, features=features or "None provided",
                                  title=listing.title, description=visible_text(listing.description),
                                  keywords=", ".join(listing.keywords))
    try:
        data, _ = await llm.create_json(client, model=settings.helper_model, system=CLAIMS_SYSTEM,
                                        messages=[{"role": "user", "content": prompt}],
                                        max_tokens=4000, effort="low", schema=CLAIMS_SCHEMA)
    except Exception as exc:  # noqa: BLE001 - a failed check lowers confidence, never blocks
        logger.warning("Claim check failed: {}", exc)
        listing.content_warnings.append({"code": "claim_check_failed",
                                         "message": "The claim check could not run; read the text "
                                                    "carefully before publishing."})
        return False

    for item in data.get("unsupported") or []:
        quote = str(item.get("quote") or "").strip()
        where = item.get("where")
        if len(quote) < 3:
            continue
        removed = False
        if where == "keywords":
            before = len(listing.keywords)
            listing.keywords = [k for k in listing.keywords if quote.lower() not in k]
            removed = len(listing.keywords) < before
        elif where == "description":
            listing.description, removed = remove_passage(listing.description, quote)
        elif where == "title" and quote.lower() in listing.title.lower():
            # A title can't lose a phrase safely; flag it for the seller instead.
            listing.content_warnings.append({
                "code": "unsupported_claim_title",
                "message": f"The title says \"{quote}\", which your details don't mention. "
                           f"Edit it if it isn't true."})
            continue
        if removed:
            listing.content_warnings.append({
                "code": "unsupported_claim",
                "message": f"Removed \"{quote}\" because your details don't mention it."})
    return True
