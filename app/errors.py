from fastapi import HTTPException


def bad_request(message: str) -> HTTPException:
    return HTTPException(status_code=400, detail=message)


def unauthorized(message: str) -> HTTPException:
    return HTTPException(status_code=401, detail=message)


def forbidden(message: str) -> HTTPException:
    return HTTPException(status_code=403, detail=message)


def not_found(message: str) -> HTTPException:
    return HTTPException(status_code=404, detail=message)


def conflict(message: str) -> HTTPException:
    return HTTPException(status_code=409, detail=message)


def too_many(message: str, retry_after: int = 0) -> HTTPException:
    headers = {"Retry-After": str(int(retry_after))} if retry_after > 0 else None
    return HTTPException(status_code=429, detail=message, headers=headers)
