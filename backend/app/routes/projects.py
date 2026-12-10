"""Project routes, split out of main.py."""

from .. import main as _main
from ..main import *  # noqa: F401,F403


@app.get("/api/projects", response_model=list[ProjectOutput])
def list_projects(db: Session = Depends(get_scoped_db), _: User = Depends(require_permission("projects", "view"))):
    return list(db.scalars(scoped_query(db, Project).order_by(Project.created_at.desc())))


@app.post("/api/projects", response_model=ProjectOutput, status_code=201)
def create_project(body: ProjectInput, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("projects", "create"))):
    validate_project_contractors(db, user, body)
    values = record_values(body, {"document_ids"})
    values["tasks"] = [entry.model_dump(mode="json") for entry in body.tasks]
    values["milestones"] = [entry.model_dump(mode="json") for entry in body.milestones]
    record = Project(**values, community_id=db.info["community_id"])
    set_work_item_links(db, user, record, body, "projects")
    set_document_links(db, user, record, body.document_ids)
    db.add(record)
    db.flush()
    _main.record_audit(db, user, "create", "project", record.id, record.title)
    db.commit()
    db.refresh(record)
    return record


@app.patch("/api/projects/{record_id}", response_model=ProjectOutput)
def update_project(record_id: int, body: ProjectInput, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("projects", "edit"))):
    record = scoped_record(db, Project, record_id)
    if not record:
        raise HTTPException(status_code=404, detail="Projekt nicht gefunden")
    validate_project_contractors(db, user, body, record)
    before = ProjectOutput.model_validate(record).model_dump(mode="json")
    values = record_values(body, {"document_ids"})
    set_work_item_links(db, user, record, body, "projects")
    set_document_links(db, user, record, body.document_ids)
    values["tasks"] = [entry.model_dump(mode="json") for entry in body.tasks]
    values["milestones"] = [entry.model_dump(mode="json") for entry in body.milestones]
    for key, value in values.items():
        setattr(record, key, value)
    _main.apply_record_link_changes(db, user, record, "projects", body.link_changes)
    _main.record_audit(db, user, "update", "project", record.id, json.dumps({"before": before, "after": body.model_dump(mode="json")}, ensure_ascii=False))
    db.commit()
    db.refresh(record)
    return record


@app.delete("/api/projects/{record_id}", status_code=204)
def delete_project(record_id: int, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("projects", "delete"))):
    delete_record(db, user, Project, record_id, "project")
