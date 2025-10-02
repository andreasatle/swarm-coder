from pydantic import BaseModel

class StrictBaseModel(BaseModel):
    """Base model that forbids extra fields by default."""
    model_config = {
        "extra": "forbid"
    }