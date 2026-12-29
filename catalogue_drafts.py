"""Private preparation records; never creates Product, inventory or pricing rows."""

import hashlib
import json
import re
from datetime import datetime, timezone

from fastapi import Body, Depends, HTTPException, Query, Request, Response
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import AppConfigEntry

PREFIX = "catalogue.preparation."
FIELDS = frozenset(
    "sku name category productType audience description metalType purity goldColor huid metalWeight stock useDynamicPricing price makingCharge stoneCharge diamondCharge shippingCharge wastagePercent gstPercent readyToShip madeToOrder handlingDays manufacturingDays sizeAdjustmentDays sizes sizeAdjustmentSizes sizeType dispatchNotBefore image1 image2 image3 image4".split()
)
SKU = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,79}\Z")


def reserved(key):
    return str(key).lower().startswith(PREFIX)


def require_unreserved(key):
    if reserved(key):
        raise HTTPException(422, "Use the private catalogue drafts editor for this record")


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def revision(value):
    return hashlib.sha256(value.encode()).hexdigest()


def valid_sku(value):
    if not isinstance(value, str) or not SKU.fullmatch(value):
        raise HTTPException(422, "Use an uppercase catalogue SKU (letters, numbers, hyphens)")
    return value


def source_values(value, partial=False):
    if not isinstance(value, dict) or not value or set(value) - FIELDS:
        raise HTTPException(422, "Use catalogue template fields only")
    if any(not isinstance(v, str) or len(v) > 8000 or "\x00" in v for v in value.values()):
        raise HTTPException(422, "Draft values must be text, at most 8000 characters each")
    if len(encoded(value)) > 65536:
        raise HTTPException(422, "Draft exceeds 64 KB")
    if not partial:
        valid_sku(value.get("sku"))
        if not value.get("name", "").strip():
            raise HTTPException(422, "A draft needs a product name")
    return dict(value)


def output(entry):
    value = json.loads(entry.value)
    return {
        **value,
        "revision": revision(entry.value),
        "state": "preparation",
        "published": False,
        "purchase_enabled": False,
    }


def actor_id(admin):
    return str(getattr(admin, "id", "admin"))


def install(app, get_db, require_permission, log_admin_action):
    permission = require_permission("products:manage")

    @app.get("/admin/catalogue/drafts")
    def list_drafts(
        response: Response,
        after: str = "",
        limit: int = Query(100, ge=1, le=200),
        db: Session = Depends(get_db),
        admin=Depends(permission),
    ):
        response.headers["Cache-Control"] = "no-store"
        if after:
            valid_sku(after)
        query = db.query(AppConfigEntry).filter(AppConfigEntry.key.startswith(PREFIX))
        if after:
            query = query.filter(AppConfigEntry.key > PREFIX + after)
        entries = query.order_by(AppConfigEntry.key).limit(limit + 1).all()
        return {
            "drafts": [output(e) for e in entries[:limit]],
            "next": entries[limit - 1].key[len(PREFIX) :] if len(entries) > limit else None,
        }

    @app.post("/admin/catalogue/drafts/import")
    def import_drafts(
        request: Request,
        data: dict = Body(...),
        db: Session = Depends(get_db),
        admin=Depends(permission),
    ):
        if set(data) != {"rows", "source_sha256"}:
            raise HTTPException(422, "Supply rows and the source workbook SHA-256")
        source = data["source_sha256"]
        rows = data["rows"]
        if not isinstance(source, str) or not re.fullmatch(r"[a-f0-9]{64}", source):
            raise HTTPException(422, "Invalid source workbook SHA-256")
        if not isinstance(rows, list) or not 1 <= len(rows) <= 50:
            raise HTTPException(422, "Import between 1 and 50 drafts at a time")
        values = [source_values(row) for row in rows]
        if len({v["sku"] for v in values}) != len(values):
            raise HTTPException(422, "Repeated SKU in draft batch")
        if len(encoded(values)) > 512 * 1024:
            raise HTTPException(422, "Draft batch exceeds 512 KB")
        now = datetime.now(timezone.utc).isoformat()
        created, unchanged = [], []
        try:
            for fields in values:
                sku = fields["sku"]
                digest = revision(encoded(fields))
                entry = db.query(AppConfigEntry).filter_by(key=PREFIX + sku).first()
                if entry is not None:
                    saved = json.loads(entry.value)
                    if saved.get("import_hash") != digest:
                        raise HTTPException(
                            409, "SKU already has a different draft; review it individually"
                        )
                    unchanged.append(sku)
                    continue
                value = {
                    "sku": sku,
                    "source_values": fields,
                    "source_sha256": source,
                    "import_hash": digest,
                    "created_at": now,
                    "updated_at": now,
                    "created_by": actor_id(admin),
                    "updated_by": actor_id(admin),
                    "edit_sequence": 0,
                }
                db.add(
                    AppConfigEntry(
                        key=PREFIX + sku,
                        value=encoded(value),
                        is_public=False,
                        description="Private catalogue preparation",
                    )
                )
                created.append(sku)
            db.commit()
        except HTTPException:
            db.rollback()
            raise
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                409, "Concurrent draft import; reload and retry the same batch"
            ) from None
        log_admin_action(request, admin, "import", "catalogue_preparation", None)
        return {"created": created, "unchanged": unchanged, "published_count": 0}

    @app.get("/admin/catalogue/drafts/{sku}")
    def get_draft(
        sku: str, response: Response, db: Session = Depends(get_db), admin=Depends(permission)
    ):
        response.headers["Cache-Control"] = "no-store"
        entry = db.query(AppConfigEntry).filter_by(key=PREFIX + valid_sku(sku)).first()
        if entry is None:
            raise HTTPException(404, "Draft not found")
        return output(entry)

    @app.patch("/admin/catalogue/drafts/{sku}")
    def edit_draft(
        sku: str,
        request: Request,
        data: dict = Body(...),
        db: Session = Depends(get_db),
        admin=Depends(permission),
    ):
        valid_sku(sku)
        if set(data) != {"revision", "source_values"}:
            raise HTTPException(422, "Supply the current revision and changed draft fields")
        fields = source_values(data["source_values"], partial=True)
        if "sku" in fields and fields["sku"] != sku:
            raise HTTPException(422, "The draft SKU cannot be changed")
        entry = db.query(AppConfigEntry).filter_by(key=PREFIX + sku).first()
        if entry is None:
            raise HTTPException(404, "Draft not found")
        old = entry.value
        if data["revision"] != revision(old):
            raise HTTPException(409, "Draft changed; reload before saving")
        value = json.loads(old)
        value["source_values"].update(fields)
        source_values(value["source_values"])
        value.update(
            updated_at=datetime.now(timezone.utc).isoformat(),
            updated_by=actor_id(admin),
            edit_sequence=value["edit_sequence"] + 1,
        )
        new = encoded(value)
        result = db.execute(
            update(AppConfigEntry)
            .where(AppConfigEntry.id == entry.id, AppConfigEntry.value == old)
            .values(value=new, is_public=False)
        )
        if result.rowcount != 1:
            db.rollback()
            raise HTTPException(409, "Draft changed; reload before saving")
        db.commit()
        db.refresh(entry)
        log_admin_action(request, admin, "update", "catalogue_preparation", entry.id)
        return output(entry)
