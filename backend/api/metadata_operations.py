"""
File details for one path (``POST /api/metadata/extract``).

The title page's "reassign" dialog uses it to show the size and dates of the
file it is about to move. The path has to be inside an allowed root.
"""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from typing import Any, Dict, Optional
import time

from utils.exceptions import PathSecurityError
from utils.logging import logger

router = APIRouter()


class ExtractMetadataRequest(BaseModel):
    filePath: str


class ApiResponse(BaseModel):
    success: bool
    data: Optional[Dict[str, Any]] = None
    error: Optional[Dict[str, Any]] = None
    timestamp: str


@router.post("/extract")
async def extract_metadata(request: ExtractMetadataRequest, req: Request):
    """Size, dates and (for media files) technical details of one file."""
    try:
        file_manager = req.app.state.file_manager
        if not file_manager.validate_path_security(request.filePath):
            raise PathSecurityError(f"Path not allowed: {request.filePath}")

        return ApiResponse(
            success=True,
            data={
                "filePath": request.filePath,
                "fileMetadata": file_manager.get_file_metadata(request.filePath),
            },
            timestamp=str(int(time.time())),
        )
    except PathSecurityError as e:
        raise HTTPException(status_code=403, detail={
            "type": "PathSecurityError",
            "message": str(e),
            "code": "INVALID_PATH",
        })
    except Exception as e:
        logger.error("Unexpected error reading file details", path=request.filePath, error=str(e))
        raise HTTPException(status_code=500, detail={
            "type": "InternalServerError",
            "message": "Could not read the file details",
            "code": "INTERNAL_ERROR",
        })
