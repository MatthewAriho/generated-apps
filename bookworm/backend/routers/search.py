import os
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import get_db
from auth import get_current_user
import models
from services.prowlarr import search as prowlarr_search, download as prowlarr_download
from services import bookshelf as bookshelf_service

router = APIRouter()


@router.get("/settings/integrations")
def get_integrations(current_user: models.User = Depends(get_current_user)):
    prowlarr_url = os.getenv("PROWLARR_URL", "")
    prowlarr_key = os.getenv("PROWLARR_API_KEY", "")
    return {
        "prowlarr_url": prowlarr_url,
        "prowlarr_configured": bool(prowlarr_url and prowlarr_key),
        "bookshelf_port": os.getenv("BOOKSHELF_PORT", os.getenv("READARR_PORT", "8788")),
        # Auto-discovered from Bookshelf's own config.xml when not in env, so
        # this can be true without the user configuring anything by hand.
        "bookshelf_configured": bookshelf_service.is_configured(),
    }


# Both prefixes are served: /bookshelf/* is canonical, /readarr/* stays as an
# alias so a browser running a cached older bundle keeps working after deploy.
@router.get("/bookshelf/status")
@router.get("/readarr/status")
async def bookshelf_status(current_user: models.User = Depends(get_current_user)):
    """Never raises — the Settings panel wants to render the failure reason."""
    return await bookshelf_service.status()


@router.get("/bookshelf/search")
@router.get("/readarr/search")
async def bookshelf_search(
    q: str = Query(..., min_length=1),
    current_user: models.User = Depends(get_current_user),
):
    try:
        return {"results": await bookshelf_service.search(q)}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Bookshelf error: {str(e)}")


class BookshelfAddRequest(BaseModel):
    foreign_book_id: str
    search_for_book: bool = True


@router.post("/bookshelf/add")
@router.post("/readarr/add")
async def bookshelf_add(
    req: BookshelfAddRequest,
    current_user: models.User = Depends(get_current_user),
):
    try:
        result = await bookshelf_service.add_book(
            req.foreign_book_id, search_for_book=req.search_for_book
        )
        return {"status": "added",
                "book": {"id": result.get("id"), "title": result.get("title")}}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Bookshelf error: {str(e)}")


@router.get("/bookshelf/queue")
@router.get("/readarr/queue")
async def bookshelf_queue(current_user: models.User = Depends(get_current_user)):
    try:
        return {"queue": await bookshelf_service.queue()}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Bookshelf error: {str(e)}")


class DownloadRequest(BaseModel):
    guid: str
    indexer_id: int


@router.get("/search/prowlarr")
async def search_prowlarr(
    q: str = Query(..., min_length=1),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    try:
        results = await prowlarr_search(q)
        return {"results": results}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Prowlarr error: {str(e)}")


@router.post("/search/download")
async def download_book(
    req: DownloadRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    try:
        result = await prowlarr_download(req.guid, req.indexer_id)
        return {"status": "queued", "detail": result}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Prowlarr error: {str(e)}")
