"""
Prediction routes for REST API endpoints.
"""

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.ml.candle_buffer import MIN_CANDLES, MODEL_INTERVAL, MODEL_SYMBOL
from app.ml.indicators import FEATURES, WINDOW
from app.ml.model_manager import model_manager
from app.services.candle_backfill import is_current

router = APIRouter(prefix="/predictions", tags=["Predictions"])


class PredictionResponse(BaseModel):
    """Response model for prediction endpoint."""

    symbol: str
    interval: str
    as_of: str  # close time of the newest candle, UTC
    last_close: float
    probability_up: float  # that the next candle closes higher than last_close


class BufferStatusResponse(BaseModel):
    """Response model for buffer status."""

    model_loaded: bool
    buffers: dict


class ModelInfoResponse(BaseModel):
    """Response model for model info."""

    loaded: bool
    window_size: int
    feature_cols: list[str]
    trained_until: str | None
    evaluation: dict  # how often the model was right on later hours


@router.get("/predict", response_model=PredictionResponse)
async def get_prediction(
    symbol: str = Query(default="BTCUSDT", description="Trading symbol"),
    interval: str = Query(default="1h", description="Time interval"),
):
    """
    How likely the next hourly candle closes higher than the last one.

    - **symbol**: Trading pair symbol; only BTCUSDT is supported
    - **interval**: Time interval; only 1h is supported

    The probability stays close to 50%, and it is no trading signal:
    `/predictions/model-info` says how often the model was right.
    """
    symbol = symbol.upper()
    if (symbol, interval) != (MODEL_SYMBOL, MODEL_INTERVAL):
        raise HTTPException(
            status_code=422,
            detail=f"Model was trained on {MODEL_SYMBOL} {MODEL_INTERVAL} only",
        )

    if not model_manager.is_loaded:
        raise HTTPException(
            status_code=503,
            detail="Model not loaded. Please try again later."
        )

    current = await is_current(symbol, interval)
    if not model_manager.can_predict(symbol, interval):
        buffer_status = model_manager.get_buffer_status()
        current_size = 0

        if symbol in buffer_status and interval in buffer_status[symbol]:
            current_size = buffer_status[symbol][interval]["size"]

        raise HTTPException(
            status_code=400,
            detail={
                "error": "Insufficient data for prediction",
                "symbol": symbol,
                "interval": interval,
                "current_buffer_size": current_size,
                "required_size": MIN_CANDLES,
                "message": f"Need {MIN_CANDLES} candles, have {current_size}"
            }
        )

    if not current:
        raise HTTPException(
            status_code=503,
            detail=(
                f"No new prices for {symbol} since "
                f"{model_manager.buffer.as_of(symbol, interval)}"
            ),
        )

    return PredictionResponse(**model_manager.predict(symbol, interval))


@router.get("/buffer-status", response_model=BufferStatusResponse)
async def get_buffer_status():
    """
    Get the status of all price buffers.

    Returns information about how much data is available for each symbol/interval.
    """
    return BufferStatusResponse(
        model_loaded=model_manager.is_loaded,
        buffers=model_manager.get_buffer_status(),
    )


@router.get("/model-info", response_model=ModelInfoResponse)
async def get_model_info():
    """
    Get information about the loaded model.

    Returns model configuration and metadata.
    """
    return ModelInfoResponse(
        loaded=model_manager.is_loaded,
        window_size=WINDOW,
        feature_cols=FEATURES,
        trained_until=model_manager.trained_until,
        evaluation=model_manager.evaluation,
    )


@router.get("/symbols")
async def get_available_symbols():
    """
    Get list of symbols with available data.
    """
    buffer_status = model_manager.get_buffer_status()

    symbols = []
    for symbol, intervals in buffer_status.items():
        for interval, status in intervals.items():
            symbols.append({
                "symbol": symbol,
                "interval": interval,
                "ready": status["ready"],
                "buffer_size": status["size"],
                "required_size": status["required"],
            })

    return {
        "symbols": symbols,
        "model_loaded": model_manager.is_loaded,
    }
