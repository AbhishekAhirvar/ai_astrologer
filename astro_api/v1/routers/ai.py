"""
AI Prediction Router
Handles AI astrological prediction endpoints
"""
from typing import List, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.ai import get_astrology_prediction
from backend.logger import logger
from backend.guru import suggestions, lookup, detect_question_type
from backend.schemas import ChartResponse
from astro_api.v1.config import Settings, get_settings
from astro_api.v1.deps import check_rate_limit


router = APIRouter(prefix="/ai", tags=["AI"])


class PredictionRequest(BaseModel):
    """Request model for AI predictions"""
    chart_data: ChartResponse = Field(..., description="Chart data from generate-chart endpoint")
    question: str = Field(..., min_length=1, max_length=500)
    bot_mode: Literal["lite", "pro"] = "pro"
    is_kp_mode: bool = Field(default=False, description="Use KP astrology mode")


class PredictionResponse(BaseModel):
    """Response model for AI predictions"""
    answer: str
    suggestions: List[str] = Field(default_factory=list)


@router.post("/predict", response_model=PredictionResponse, dependencies=[Depends(check_rate_limit)])
async def ai_predict(
    request: PredictionRequest,
    settings: Settings = Depends(get_settings),
) -> PredictionResponse:
    """
    Get AI astrological prediction
    
    - **chart_data**: Chart data object from generate-chart endpoint
    - **question**: Astrological question to ask
    - **is_kp_mode**: Use Krishnamurti Paddhati (KP) astrology mode
    """
    api_key = settings.openai_api_key
    if not api_key and not lookup(request.question) and detect_question_type(request.question) != "general":
        raise HTTPException(status_code=503, detail="AI service not configured")
    try:
        answer = await get_astrology_prediction(
            request.chart_data, request.question, api_key=api_key,
            is_kp_mode=request.is_kp_mode, bot_mode=request.bot_mode,
        )
        return PredictionResponse(answer=answer, suggestions=suggestions(request.question))
    except Exception as exc:
        logger.error("Prediction failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=502, detail="Prediction unavailable") from exc
