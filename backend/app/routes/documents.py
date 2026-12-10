"""Document routes, split out of main.py."""

from .. import main as _main
from ..main import *  # noqa: F401,F403


@app.get("/api/documents", response_model=list[DocumentOutput])
def list_documents(include_versions: bool = False, db: Session = Depends(get_scoped_db),
                   _: User = Depends(require_permission("documents", "view"))):
    return document_catalog(db, include_versions)


@app.post("/api/documents", response_model=DocumentOutput, status_code=201)
async def upload_document(
    name: str,
    category: str = "Allgemein",
    version: str = "1.0",
    document_date: date | None = None,
    notes: str = Query(default="", max_length=20000),
    work_item_ids: list[int] | None = Query(default=None),
    create_work_item: bool = False,
    file: UploadFile = File(...),
    db: Session = Depends(get_scoped_db),
    user: User = Depends(require_permission("documents", "create")),
):
    validate_document_category(db, category)
    try:
        links = WorkItemLinksInput(work_item_ids=work_item_ids, create_work_item=create_work_item)
    except ValueError as error:
        raise HTTPException(422, "Ungültige oder doppelte Vorgangs-IDs") from error
    link_record = Document(name=name, notes=notes, community_id=db.info["community_id"])
    set_work_item_links(db, user, link_record, links, "documents")
    extension = Path(file.filename or "").suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Dateityp nicht unterstützt")
    stored_name = f"{uuid.uuid4().hex}{extension}"
    destination = UPLOAD_DIR / stored_name
    limit_bytes = document_upload_bytes(db)
    size = 0
    try:
        with destination.open("wb") as output:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > limit_bytes:
                    raise HTTPException(status_code=413, detail=document_size_error(limit_bytes))
                output.write(chunk)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    document = Document(
        community_id=db.info["community_id"],
        name=name,
        category=category,
        version=version,
        filename=stored_name,
        original_filename=file.filename,
        content_type=file.content_type or "application/octet-stream",
        uploaded_by=user.email,
        document_date=document_date,
        notes=notes,
        storage_type="local",
        size_bytes=size,
        work_item_ids=link_record.work_item_ids,
    )
    try:
        db.add(document)
        db.flush()
        _main.record_audit(db, user, "upload", "document", document.id, name)
        db.commit()
    except Exception:
        db.rollback()
        destination.unlink(missing_ok=True)
        raise
    db.refresh(document)
    return document


@app.get("/api/documents/{document_id}/download")
def download_document(document_id: int, db: Session = Depends(get_scoped_db), _: User = Depends(require_permission("documents", "view"))):
    from fastapi.responses import FileResponse
    from ..onedrive import document_file

    document = scoped_record(db, Document, document_id)
    if not document:
        raise HTTPException(status_code=404, detail="Dokument nicht gefunden")
    path = document_file(_main, db, document)
    filename = document.original_filename or (document.name if document.name.lower().endswith(path.suffix) else document.name + path.suffix)
    return FileResponse(path, media_type=PREVIEW_TYPES.get(path.suffix, document.content_type), filename=filename)


@app.get("/api/documents/{document_id}/preview")
def preview_document(document_id: int, db: Session = Depends(get_scoped_db), _: User = Depends(require_permission("documents", "view"))):
    from fastapi.responses import FileResponse
    from ..onedrive import document_file

    document = scoped_record(db, Document, document_id)
    if not document:
        raise HTTPException(status_code=404, detail="Dokument nicht gefunden")
    media_type = PREVIEW_TYPES.get(Path(document.filename).suffix.lower())
    if not media_type:
        raise HTTPException(status_code=415, detail="Für diesen Dateityp ist keine Browser-Vorschau verfügbar")
    path = document_file(_main, db, document)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Datei wurde nicht gefunden")
    return FileResponse(path, media_type=media_type, headers={"Content-Disposition": "inline", "X-Content-Type-Options": "nosniff"})


@app.patch("/api/documents/{document_id}", response_model=DocumentOutput)
def update_document(document_id: int, body: DocumentInput, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("documents", "edit"))):
    existing = scoped_record(db, Document, document_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Dokument nicht gefunden")
    if body.category != existing.category:
        validate_document_category(db, body.category)
    if (body.name, body.category) != (existing.name, existing.category):
        family = document_family(existing)
        for document in db.scalars(scoped_query(db, Document)):
            if document.id != existing.id and document_family(document) == family:
                document.name = body.name
                document.category = body.category
    apply_record_update(db, user, Document, document_id, body, "document")
    return next(entry for entry in document_catalog(db, include_versions=True) if entry["id"] == document_id)


@app.delete("/api/documents/{record_id}", status_code=204)
def delete_document(record_id: int, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("documents", "delete"))):
    from ..onedrive import cache_path

    document = scoped_record(db, Document, record_id)
    cached_file = cache_path(_main, document) if document and document.storage_type == "onedrive" else None
    delete_record(db, user, Document, record_id, "document")
    if cached_file:
        cached_file.unlink(missing_ok=True)
