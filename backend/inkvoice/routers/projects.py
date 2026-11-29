"""项目管理、多本 EPUB/TXT 批量导入与章节浏览路由。"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from inkvoice import db
from inkvoice.models import ProjectCreate, ProjectUpdate, ReorderFilesRequest
from inkvoice.parsers import parse_ebook_file

router = APIRouter(prefix="/api", tags=["projects"])


@router.get("/projects")
def list_projects() -> dict:
    return {"projects": db.list_projects()}


@router.post("/projects")
def create_project(body: ProjectCreate) -> dict:
    proj = db.create_project(
        title=body.title.strip(),
        author=body.author.strip(),
        description=body.description.strip(),
        genre=body.genre.strip(),
        narrator_pov=body.narrator_pov,
    )
    return {"project": proj}


@router.get("/projects/{project_id}")
def get_project(project_id: str) -> dict:
    proj = db.get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    return {
        "project": proj,
        "source_files": db.list_source_files(project_id),
        "chapters": db.list_chapters(project_id, include_raw=False),
    }


@router.patch("/projects/{project_id}")
def update_project(project_id: str, body: ProjectUpdate) -> dict:
    proj = db.update_project(project_id, **body.model_dump(exclude_none=True))
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    return {"project": proj}


@router.delete("/projects/{project_id}")
def delete_project(project_id: str) -> dict:
    ok = db.delete_project(project_id)
    if not ok:
        raise HTTPException(status_code=404, detail="项目不存在")
    p_dir = db.get_projects_dir() / project_id
    if p_dir.exists():
        shutil.rmtree(p_dir, ignore_errors=True)
    return {"ok": True}


@router.post("/projects/{project_id}/files")
async def upload_project_files(
    project_id: str,
    files: Annotated[list[UploadFile], File(...)],
) -> dict:
    proj = db.get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")

    p_dir = db.project_dir(project_id)
    sources_dir = p_dir / "sources"
    imported: list[dict] = []

    for upload in files:
        orig_name = Path(upload.filename or "book.txt").name
        ext = Path(orig_name).suffix.lower()
        if ext not in (".epub", ".txt"):
            raise HTTPException(status_code=400, detail=f"不支持的文件格式: {orig_name}，仅支持 .epub 和 .txt")

        save_name = f"{db.new_id('f')}_{orig_name}"
        dest_path = sources_dir / save_name
        content = await upload.read()
        dest_path.write_bytes(content)

        cover_target = None if proj.get("cover_path") else p_dir
        parsed = parse_ebook_file(dest_path, cover_out_dir=cover_target)
        if not parsed.chapters:
            dest_path.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail=f"文件《{orig_name}》未解析出任何有效正文内容")

        # 回填作者/封面（仅当项目尚未设置时）
        updates: dict = {}
        if parsed.author and not proj.get("author"):
            updates["author"] = parsed.author
        if parsed.cover_path and not proj.get("cover_path"):
            updates["cover_path"] = parsed.cover_path
        if updates:
            proj = db.update_project(project_id, **updates) or proj

        sf = db.add_source_file_with_chapters(
            project_id=project_id,
            filename=orig_name,
            file_type=ext.lstrip("."),
            file_path=str(dest_path),
            chapters_data=[
                {
                    "volume_title": c.volume_title,
                    "title": c.title,
                    "raw_text": c.raw_text,
                }
                for c in parsed.chapters
            ],
        )
        imported.append(sf)

    return {
        "imported": imported,
        "project": db.get_project(project_id),
        "source_files": db.list_source_files(project_id),
        "chapters": db.list_chapters(project_id, include_raw=False),
    }


@router.put("/projects/{project_id}/files/reorder")
def reorder_files(project_id: str, body: ReorderFilesRequest) -> dict:
    if not db.get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    db.reorder_source_files(project_id, body.file_ids)
    return {
        "source_files": db.list_source_files(project_id),
        "chapters": db.list_chapters(project_id, include_raw=False),
    }


@router.delete("/projects/{project_id}/files/{file_id}")
def delete_file(project_id: str, file_id: str) -> dict:
    source_files = db.list_source_files(project_id)
    target_sf = next((sf for sf in source_files if sf["id"] == file_id), None)
    target_chapters = [
        c["id"]
        for c in db.list_chapters(project_id, include_raw=False)
        if c.get("source_file_id") == file_id
    ]
    ok = db.delete_source_file(project_id, file_id)
    if not ok:
        raise HTTPException(status_code=404, detail="源文件不存在")

    # 清理磁盘上已删除的源文件与对应章节音频缓存
    if target_sf and target_sf.get("file_path"):
        try:
            Path(target_sf["file_path"]).unlink(missing_ok=True)
        except Exception:
            pass
    p_dir = db.project_dir(project_id)
    for ch_id in target_chapters:
        shutil.rmtree(p_dir / "audio" / ch_id, ignore_errors=True)

    return {
        "ok": True,
        "project": db.get_project(project_id),
        "source_files": db.list_source_files(project_id),
        "chapters": db.list_chapters(project_id, include_raw=False),
    }


@router.get("/projects/{project_id}/cover")
def get_cover(project_id: str):
    proj = db.get_project(project_id)
    if not proj or not proj.get("cover_path"):
        raise HTTPException(status_code=404, detail="无封面")
    cp = Path(proj["cover_path"])
    if not cp.exists():
        raise HTTPException(status_code=404, detail="封面文件不存在")
    return FileResponse(cp)


@router.get("/projects/{project_id}/chapters")
def list_chapters(project_id: str) -> dict:
    if not db.get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    return {"chapters": db.list_chapters(project_id, include_raw=False)}


@router.get("/chapters/{chapter_id}")
def get_chapter(chapter_id: str) -> dict:
    ch = db.get_chapter(chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="章节不存在")
    return {"chapter": ch}
