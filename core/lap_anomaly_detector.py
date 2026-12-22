"""單圈基準學習與 2D 軌跡異常殘差偵測模組。

參考現代時間序列神經網路架構（DLinear + SeriesDecomp + RevIN + HuberLoss，
以及可選 PyTorch iTransformer 跨通道注意力模型）：
1. 以基準單圈（Reference / Baseline Lap）學習多變量物理動態（車速、高度、加減速、彎道曲率）。
2. 在目標單圈上執行嚴格因果預測並計算基準校正後的標準化殘差（Anomaly Z-Score, σ）。
3. 產出逐點異常分數供 2D 軌跡熱圖著色，並萃取 Top-K 異常熱點（Hotspots）供快速跳轉診斷。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from core.csv_loader import detect_coord_columns

logger = logging.getLogger(__name__)

TELEMETRY_CHANNELS: Tuple[str, ...] = ("G Speed", "R Scale 1", "R Scale 2")
SUPPORTED_TARGETS: Tuple[str, ...] = ("ALL", "R Scale 1", "R Scale 2", "G Speed")
SUPPORTED_MODELS: Tuple[str, ...] = ("dlinear", "itransformer")


def is_torch_available() -> bool:
    """回傳目前環境是否可匯入 PyTorch（用於 iTransformer 進階後端）。"""
    try:
        import torch  # noqa: F401
        return True
    except Exception:
        return False


@dataclass(frozen=True)
class AnomalyHotspot:
    """代表目標單圈上的一個高異常殘差熱點。"""

    rank: int
    index: int
    score: float
    raw_residual: float
    dominant_channel: str
    x: float
    y: float
    time_str: str


@dataclass
class LapAnomalyResult:
    """單圈基準學習與殘差異常分析完整結果。"""

    baseline_run_id: int
    baseline_label: str
    target_run_id: int
    target_label: str
    model_type: str
    target_channel: str
    look_back: int
    horizon: int
    use_revin: bool
    threshold_sigma: float
    target_df: pd.DataFrame
    scores: np.ndarray
    raw_residuals: Dict[str, np.ndarray] = field(default_factory=dict)
    predictions: Dict[str, np.ndarray] = field(default_factory=dict)
    channel_scores: Dict[str, np.ndarray] = field(default_factory=dict)
    baseline_rmse: Dict[str, float] = field(default_factory=dict)
    target_rmse: Dict[str, float] = field(default_factory=dict)
    anomaly_ratio: float = 0.0
    hotspots: List[AnomalyHotspot] = field(default_factory=list)


# ----------------------------------------------------------------------
# 嚴格因果遙測物理特徵工程
# ----------------------------------------------------------------------


def _safe_diff(values: np.ndarray) -> np.ndarray:
    out = np.zeros_like(values, dtype=float)
    if len(values) > 1:
        out[1:] = np.diff(values)
    return out


def _compute_causal_curvature(df: pd.DataFrame) -> Optional[np.ndarray]:
    """從 2D 座標（Longitude/Latitude 或 X/Y）計算嚴格因果航向變化率（彎道曲率近似）。"""
    coords = detect_coord_columns(df)
    if coords is None or len(df) < 3:
        return None
    x_col, y_col = coords
    xs = pd.to_numeric(df[x_col], errors="coerce").ffill().bfill().to_numpy(dtype=float)
    ys = pd.to_numeric(df[y_col], errors="coerce").ffill().bfill().to_numpy(dtype=float)

    dx = _safe_diff(xs)
    dy = _safe_diff(ys)
    step_dist = np.hypot(dx, dy)
    heading = np.arctan2(dy, dx)

    d_heading = np.zeros_like(heading)
    if len(heading) > 2:
        raw_dh = heading[1:] - heading[:-1]
        wrapped = np.arctan2(np.sin(raw_dh), np.cos(raw_dh))
        d_heading[1:] = wrapped

    # 靜止或極低位移時遮罩航向雜訊
    min_move = max(float(np.nanmedian(step_dist)) * 0.15, 1e-7)
    d_heading[step_dist < min_move] = 0.0
    return np.nan_to_num(d_heading, nan=0.0, posinf=0.0, neginf=0.0)


def build_telemetry_features(df: pd.DataFrame, target_col: str) -> Tuple[np.ndarray, List[str]]:
    """建構嚴格因果的多變量遙測特徵矩陣 (T, C)，確保第 0 欄恆為目標通道。"""
    if target_col not in df.columns:
        raise ValueError(f"資料缺少目標欄位: {target_col}")

    cols: List[np.ndarray] = []
    names: List[str] = []

    def _col_array(name: str) -> np.ndarray:
        s = pd.to_numeric(df[name], errors="coerce").ffill().bfill().fillna(0.0)
        return np.nan_to_num(s.to_numpy(dtype=float), nan=0.0, posinf=0.0, neginf=0.0)

    # 通道 0：目標欄位
    cols.append(_col_array(target_col))
    names.append(target_col)

    # 其他可用遙測主通道
    for ch in TELEMETRY_CHANNELS:
        if ch != target_col and ch in df.columns:
            cols.append(_col_array(ch))
            names.append(ch)

    # 縱向加減速度近似
    if "G Speed" in df.columns:
        cols.append(_safe_diff(_col_array("G Speed")))
        names.append("d_speed")

    # 高度壓縮／回彈速度近似
    if "R Scale 1" in df.columns:
        cols.append(_safe_diff(_col_array("R Scale 1")))
        names.append("d_r1")
    if "R Scale 2" in df.columns:
        cols.append(_safe_diff(_col_array("R Scale 2")))
        names.append("d_r2")

    # 前後高度差（俯仰姿態 Pitch 近似）
    if "R Scale 1" in df.columns and "R Scale 2" in df.columns:
        cols.append(_col_array("R Scale 1") - _col_array("R Scale 2"))
        names.append("r_pitch")

    # 彎道曲率（航向角變化率）
    curv = _compute_causal_curvature(df)
    if curv is not None:
        cols.append(curv)
        names.append("curvature")

    matrix = np.column_stack(cols).astype(np.float64)
    return matrix, names


def build_sliding_windows(
    features: np.ndarray,
    look_back: int,
    horizon: int,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """建構嚴格因果滑動視窗。

    對每個預測目標時間點 t >= look_back + horizon - 1：
    X[k] = features[t - horizon - look_back + 1 : t - horizon + 1]  (形狀 L × C)
    y[k] = features[t, 0]                                          (目標通道於 t 之真實值)

    Returns:
        (X, y, target_indices)
    """
    n_total = len(features)
    start_t = look_back + horizon - 1
    if n_total <= start_t:
        raise ValueError(
            f"單圈資料長度 ({n_total}) 不足以建立滑動視窗（至少需 {start_t + 1} 筆，"
            f"look_back={look_back}, horizon={horizon}）"
        )

    n_samples = n_total - start_t
    n_feat = features.shape[1]
    X = np.empty((n_samples, look_back, n_feat), dtype=np.float64)
    y = np.empty(n_samples, dtype=np.float64)
    indices = np.arange(start_t, n_total, dtype=int)

    for k, t in enumerate(indices):
        end_in = t - horizon + 1
        X[k] = features[end_in - look_back : end_in]
        y[k] = features[t, 0]

    return X, y, indices


# ----------------------------------------------------------------------
# 共用積木（NumPy 版 SeriesDecomp & RevIN）
# ----------------------------------------------------------------------


def _moving_avg_edge_pad(x: np.ndarray, kernel_size: int) -> np.ndarray:
    """邊界值複製補齊之對稱移動平均（對應 D:\\deep-learning MovingAvg）。

    x: (N, L, C) -> (N, L, C)
    """
    k = kernel_size if kernel_size % 2 == 1 else kernel_size + 1
    k = max(1, min(k, x.shape[1]))
    if k <= 1:
        return x.copy()
    pad = (k - 1) // 2
    x_pad = np.pad(x, ((0, 0), (pad, pad), (0, 0)), mode="edge")
    csum = np.cumsum(x_pad, axis=1)
    csum = np.pad(csum, ((0, 0), (1, 0), (0, 0)), mode="constant", constant_values=0.0)
    return (csum[:, k:, :] - csum[:, :-k, :]) / float(k)


def series_decomp_numpy(x: np.ndarray, kernel_size: int = 5) -> Tuple[np.ndarray, np.ndarray]:
    """趨勢－季節分解（Zeng et al., AAAI 2023）：回傳 (seasonal, trend)。"""
    trend = _moving_avg_edge_pad(x, kernel_size)
    seasonal = x - trend
    return seasonal, trend


def _revin_stats(x: np.ndarray, eps: float = 1e-5) -> Tuple[np.ndarray, np.ndarray]:
    mean = x.mean(axis=1, keepdims=True)
    var = x.var(axis=1, keepdims=True)
    std = np.sqrt(var + eps)
    return mean, std


# ----------------------------------------------------------------------
# 後端 1：純 NumPy DLinear（SeriesDecomp + RevIN + Huber IRLS + L2）
# ----------------------------------------------------------------------


class NumpyDLinearForecaster:
    """純 NumPy 實作的 DLinear 基準模型（零 PyTorch 依賴，適合打包 .exe）。

    - 支援 RevIN 實例正規化（抗跨場次基準高度／速度漂移）
    - 使用 SeriesDecomp 拆分季節項與趨勢項
    - 以 Huber IRLS + L2 Ridge 穩健最佳化，抵抗路緣石尖峰離群值
    """

    def __init__(
        self,
        look_back: int = 12,
        moving_avg: int = 5,
        use_revin: bool = True,
        ridge_alpha: float = 1.0,
        huber_delta: float = 1.345,
        irls_iters: int = 5,
    ) -> None:
        self.look_back = look_back
        self.moving_avg = moving_avg
        self.use_revin = use_revin
        self.ridge_alpha = ridge_alpha
        self.huber_delta = huber_delta
        self.irls_iters = irls_iters

        self._feat_mean: Optional[np.ndarray] = None
        self._feat_std: Optional[np.ndarray] = None
        self._weights: Optional[np.ndarray] = None

    def _prepare_design_matrix(
        self,
        X: np.ndarray,
        fit_scaler: bool = False,
    ) -> Tuple[np.ndarray, Optional[np.ndarray], Optional[np.ndarray]]:
        if self.use_revin:
            mean, std = _revin_stats(X)
            X_norm = (X - mean) / std
            target_mean = mean[:, 0, 0]
            target_std = std[:, 0, 0]
        else:
            if fit_scaler:
                self._feat_mean = X.mean(axis=(0, 1), keepdims=True)
                self._feat_std = np.sqrt(X.var(axis=(0, 1), keepdims=True) + 1e-6)
            assert self._feat_mean is not None and self._feat_std is not None
            X_norm = (X - self._feat_mean) / self._feat_std
            target_mean = np.full(len(X), float(self._feat_mean[0, 0, 0]))
            target_std = np.full(len(X), float(self._feat_std[0, 0, 0]))

        seasonal, trend = series_decomp_numpy(X_norm, kernel_size=self.moving_avg)
        n_samples = X.shape[0]
        phi = np.concatenate(
            [
                seasonal.reshape(n_samples, -1),
                trend.reshape(n_samples, -1),
                np.ones((n_samples, 1), dtype=np.float64),
            ],
            axis=1,
        )
        return phi, target_mean, target_std

    def fit(self, X: np.ndarray, y: np.ndarray) -> "NumpyDLinearForecaster":
        phi, t_mean, t_std = self._prepare_design_matrix(X, fit_scaler=True)
        assert t_mean is not None and t_std is not None
        y_norm = (y - t_mean) / t_std

        n_samples, n_params = phi.shape
        reg = np.eye(n_params, dtype=np.float64) * self.ridge_alpha
        reg[-1, -1] = 1e-6  # 不過度懲罰截距項

        sample_w = np.ones(n_samples, dtype=np.float64)
        w = np.zeros(n_params, dtype=np.float64)

        for _ in range(max(1, self.irls_iters)):
            phi_w = phi * sample_w[:, None]
            lhs = phi_w.T @ phi + reg
            rhs = phi_w.T @ y_norm
            try:
                w = np.linalg.solve(lhs, rhs)
            except np.linalg.LinAlgError:
                w = np.linalg.lstsq(lhs, rhs, rcond=None)[0]

            resid = np.abs(y_norm - phi @ w)
            scale = max(float(np.median(resid)) * 1.4826, 1e-4)
            norm_r = resid / scale
            sample_w = np.where(norm_r <= self.huber_delta, 1.0, self.huber_delta / np.maximum(norm_r, 1e-8))

        self._weights = w
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        if self._weights is None:
            raise RuntimeError("模型尚未訓練，請先呼叫 fit()")
        phi, t_mean, t_std = self._prepare_design_matrix(X, fit_scaler=False)
        assert t_mean is not None and t_std is not None
        y_norm_pred = phi @ self._weights
        return y_norm_pred * t_std + t_mean


# ----------------------------------------------------------------------
# 後端 2：PyTorch iTransformer（跨通道自注意力，選用）
# ----------------------------------------------------------------------


class TorchITransformerForecaster:
    """基於 D:\\deep-learning iTransformer 架構的 PyTorch 單圈基準學習器。"""

    def __init__(
        self,
        look_back: int = 12,
        use_revin: bool = True,
        d_model: int = 32,
        n_heads: int = 4,
        n_layers: int = 1,
        d_ff: int = 64,
        dropout: float = 0.15,
        epochs: int = 35,
        batch_size: int = 32,
        learning_rate: float = 2e-3,
        seed: int = 42,
    ) -> None:
        self.look_back = look_back
        self.use_revin = use_revin
        self.d_model = d_model
        self.n_heads = n_heads
        self.n_layers = n_layers
        self.d_ff = d_ff
        self.dropout = dropout
        self.epochs = epochs
        self.batch_size = batch_size
        self.learning_rate = learning_rate
        self.seed = seed

        self._model = None
        self._device = None
        self._feat_mean: Optional[np.ndarray] = None
        self._feat_std: Optional[np.ndarray] = None

    def _build_module(self, n_features: int):
        import torch
        import torch.nn as nn

        use_revin = self.use_revin
        look_back = self.look_back
        d_model = self.d_model
        n_heads = self.n_heads
        n_layers = self.n_layers
        d_ff = self.d_ff
        dropout = self.dropout

        class _ITransformerNet(nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.use_revin = use_revin
                if use_revin:
                    self.affine_w = nn.Parameter(torch.ones(n_features))
                    self.affine_b = nn.Parameter(torch.zeros(n_features))
                self.variate_embed = nn.Sequential(
                    nn.Linear(look_back, d_model),
                    nn.Dropout(dropout),
                )
                self.variate_pos = nn.Parameter(torch.randn(1, n_features, d_model) * 0.02)
                enc_layer = nn.TransformerEncoderLayer(
                    d_model=d_model,
                    nhead=n_heads,
                    dim_feedforward=d_ff,
                    dropout=dropout,
                    activation="gelu",
                    batch_first=True,
                    norm_first=True,
                )
                self.encoder = nn.TransformerEncoder(
                    enc_layer, num_layers=n_layers, enable_nested_tensor=False
                )
                self.norm = nn.LayerNorm(d_model)
                self.projector = nn.Linear(d_model, 1)

            def forward(self, x: torch.Tensor) -> torch.Tensor:
                if self.use_revin:
                    mean = x.mean(dim=1, keepdim=True).detach()
                    std = torch.sqrt(x.var(dim=1, keepdim=True, unbiased=False).detach() + 1e-5)
                    x_in = ((x - mean) / std) * self.affine_w + self.affine_b
                else:
                    mean = std = None
                    x_in = x

                tokens = self.variate_embed(x_in.permute(0, 2, 1)) + self.variate_pos
                encoded = self.norm(self.encoder(tokens))
                out = self.projector(encoded[:, 0, :]).squeeze(-1)

                if self.use_revin:
                    assert mean is not None and std is not None
                    out = ((out - self.affine_b[0]) / (self.affine_w[0] + 1e-10)) * std[:, 0, 0] + mean[:, 0, 0]
                return out

        return _ITransformerNet()

    def fit(self, X: np.ndarray, y: np.ndarray) -> "TorchITransformerForecaster":
        import torch
        import torch.nn as nn
        from torch.utils.data import DataLoader, TensorDataset

        torch.manual_seed(self.seed)
        np.random.seed(self.seed)

        self._device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self._feat_mean = X.mean(axis=(0, 1), keepdims=True)
        self._feat_std = np.sqrt(X.var(axis=(0, 1), keepdims=True) + 1e-6)

        X_scaled = (X - self._feat_mean) / self._feat_std
        y_scaled = (y - float(self._feat_mean[0, 0, 0])) / float(self._feat_std[0, 0, 0])

        n_samples = len(X_scaled)
        split = max(1, int(n_samples * 0.85))
        if n_samples - split < 4:
            split = n_samples

        X_tr = torch.tensor(X_scaled[:split], dtype=torch.float32)
        y_tr = torch.tensor(y_scaled[:split], dtype=torch.float32)

        has_val = split < n_samples
        if has_val:
            X_va = torch.tensor(X_scaled[split:], dtype=torch.float32, device=self._device)
            y_va = torch.tensor(y_scaled[split:], dtype=torch.float32, device=self._device)

        model = self._build_module(X.shape[2]).to(self._device)
        optimizer = torch.optim.AdamW(model.parameters(), lr=self.learning_rate, weight_decay=1e-4)
        criterion = nn.HuberLoss(delta=1.0)
        loader = DataLoader(TensorDataset(X_tr, y_tr), batch_size=min(self.batch_size, len(X_tr)), shuffle=True)

        best_val = float("inf")
        best_state = None
        wait = 0
        patience = 8

        for _ in range(self.epochs):
            model.train()
            for bx, by in loader:
                bx, by = bx.to(self._device), by.to(self._device)
                optimizer.zero_grad()
                loss = criterion(model(bx), by)
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                optimizer.step()

            if has_val:
                model.eval()
                with torch.no_grad():
                    val_loss = float(criterion(model(X_va), y_va).item())
                if val_loss < best_val - 1e-5:
                    best_val = val_loss
                    best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
                    wait = 0
                else:
                    wait += 1
                    if wait >= patience:
                        break

        if best_state is not None:
            model.load_state_dict(best_state)
        model.eval()
        self._model = model
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        import torch

        if self._model is None or self._feat_mean is None or self._feat_std is None:
            raise RuntimeError("模型尚未訓練，請先呼叫 fit()")

        X_scaled = (X - self._feat_mean) / self._feat_std
        self._model.eval()
        with torch.no_grad():
            inp = torch.tensor(X_scaled, dtype=torch.float32, device=self._device)
            pred_scaled = self._model(inp).cpu().numpy()
        return pred_scaled * float(self._feat_std[0, 0, 0]) + float(self._feat_mean[0, 0, 0])


# ----------------------------------------------------------------------
# 單圈基準學習與異常殘差熱圖主流程
# ----------------------------------------------------------------------


def _build_forecaster(model_type: str, look_back: int, use_revin: bool):
    key = model_type.lower()
    if key == "dlinear":
        moving_avg = max(3, min(7, (look_back // 2) | 1))
        return NumpyDLinearForecaster(
            look_back=look_back,
            moving_avg=moving_avg,
            use_revin=use_revin,
        )
    if key == "itransformer":
        if not is_torch_available():
            raise RuntimeError("目前環境未安裝 PyTorch，無法使用 iTransformer 模型，請改選 DLinear。")
        return TorchITransformerForecaster(
            look_back=look_back,
            use_revin=use_revin,
        )
    raise ValueError(f"不支援的模型類型: {model_type}（支援: {', '.join(SUPPORTED_MODELS)}）")


def _extract_hotspots(
    target_df: pd.DataFrame,
    scores: np.ndarray,
    raw_residuals: Dict[str, np.ndarray],
    channel_scores: Dict[str, np.ndarray],
    threshold_sigma: float,
    max_hotspots: int = 8,
    min_separation: int = 15,
) -> List[AnomalyHotspot]:
    """萃取彼此間隔 >= min_separation 的 Top-K 異常熱點峰值。"""
    if len(scores) == 0:
        return []

    coords = detect_coord_columns(target_df)
    has_time = "Time" in target_df.columns
    candidate_order = np.argsort(scores)[::-1]

    selected_indices: List[int] = []
    for idx_val in candidate_order:
        idx = int(idx_val)
        sc = float(scores[idx])
        if sc < threshold_sigma and len(selected_indices) >= 3:
            break
        if sc <= 0.0:
            break
        if all(abs(idx - prev) >= min_separation for prev in selected_indices):
            selected_indices.append(idx)
            if len(selected_indices) >= max_hotspots:
                break

    hotspots: List[AnomalyHotspot] = []
    for rank, idx in enumerate(selected_indices, start=1):
        dominant_ch = max(
            channel_scores.keys(),
            key=lambda ch: float(channel_scores[ch][idx]),
        )
        raw_res = float(raw_residuals[dominant_ch][idx])
        if coords is not None:
            x_val = float(target_df[coords[0]].iloc[idx])
            y_val = float(target_df[coords[1]].iloc[idx])
        else:
            x_val, y_val = float(idx), 0.0
        time_str = str(target_df["Time"].iloc[idx]) if has_time else f"#{idx}"
        hotspots.append(
            AnomalyHotspot(
                rank=rank,
                index=idx,
                score=float(scores[idx]),
                raw_residual=raw_res,
                dominant_channel=dominant_ch,
                x=x_val,
                y=y_val,
                time_str=time_str,
            )
        )
    return hotspots


def analyze_lap_anomaly(
    baseline_df: pd.DataFrame,
    target_df: pd.DataFrame,
    baseline_run_id: int = 1,
    baseline_label: str = "Run 1",
    target_run_id: int = 2,
    target_label: str = "Run 2",
    model_type: str = "dlinear",
    target_channel: str = "ALL",
    look_back: int = 12,
    horizon: int = 5,
    use_revin: bool = True,
    threshold_sigma: float = 2.5,
    smooth_scores_window: int = 3,
) -> LapAnomalyResult:
    """以基準單圈訓練預測模型，並在目標單圈上計算異常殘差分數與熱點。

    為防範基準圈過擬合造成殘差尺度低估，採用時間序切分（含 embargo = horizon）
    於基準圈尾端驗證段校正穩健誤差尺度（MAD / RMSE），再以全基準圈擬合最終模型推論目標圈。
    """
    if baseline_df is None or baseline_df.empty:
        raise ValueError("基準單圈資料為空")
    if target_df is None or target_df.empty:
        raise ValueError("評估單圈資料為空")

    target_key = target_channel
    if target_key == "ALL":
        channels = [ch for ch in TELEMETRY_CHANNELS if ch in baseline_df.columns and ch in target_df.columns]
        if not channels:
            raise ValueError("基準與評估單圈缺少共同的遙測欄位（G Speed / R Scale 1 / R Scale 2）")
    else:
        if target_key not in baseline_df.columns or target_key not in target_df.columns:
            raise ValueError(f"單圈資料缺少指定分析欄位: {target_key}")
        channels = [target_key]

    base_clean = baseline_df.reset_index(drop=True)
    targ_clean = target_df.reset_index(drop=True)

    # 動態夾緊視窗參數，避免短單圈直接報錯
    max_allowed = min(len(base_clean), len(targ_clean)) - 6
    if max_allowed < 4:
        raise ValueError(
            f"單圈長度過短（基準 {len(base_clean)} 筆，目標 {len(targ_clean)} 筆），無法進行基準學習"
        )
    eff_horizon = max(1, min(int(horizon), max(1, max_allowed // 3)))
    eff_look_back = max(3, min(int(look_back), max_allowed - eff_horizon))

    n_target = len(targ_clean)
    predictions: Dict[str, np.ndarray] = {}
    raw_residuals: Dict[str, np.ndarray] = {}
    channel_scores: Dict[str, np.ndarray] = {}
    baseline_rmse: Dict[str, float] = {}
    target_rmse: Dict[str, float] = {}

    for ch in channels:
        base_feat, _ = build_telemetry_features(base_clean, target_col=ch)
        targ_feat, _ = build_telemetry_features(targ_clean, target_col=ch)

        X_base, y_base, _ = build_sliding_windows(base_feat, eff_look_back, eff_horizon)
        X_targ, y_targ, targ_idx = build_sliding_windows(targ_feat, eff_look_back, eff_horizon)

        # 1. Purged 時間序留出驗證（扣除 embargo = eff_horizon）校正無偏基準誤差尺度
        n_base_win = len(X_base)
        cal_split = int(n_base_win * 0.75)
        train_end = max(0, cal_split - eff_horizon)

        if train_end >= 12 and (n_base_win - cal_split) >= 6:
            cal_model = _build_forecaster(model_type, eff_look_back, use_revin)
            cal_model.fit(X_base[:train_end], y_base[:train_end])
            cal_pred = cal_model.predict(X_base[cal_split:])
            cal_err = np.abs(y_base[cal_split:] - cal_pred)
        else:
            cal_err = None

        # 2. 以完整基準單圈訓練最終模型
        model = _build_forecaster(model_type, eff_look_back, use_revin)
        model.fit(X_base, y_base)
        base_pred = model.predict(X_base)
        base_err = np.abs(y_base - base_pred)

        ref_err = cal_err if cal_err is not None else base_err
        mad_scale = float(np.median(np.abs(ref_err - np.median(ref_err)))) * 1.4826
        rmse_scale = float(np.sqrt(np.mean(ref_err ** 2)))
        # 下限保護：避免幾乎常數的訊號造成極端爆炸分數
        channel_spread = float(np.std(y_base))
        robust_scale = max(mad_scale, rmse_scale * 0.8, channel_spread * 0.02, 1e-3)

        # 3. 推論目標單圈並計算殘差與標準化 Z-Score
        targ_pred = model.predict(X_targ)
        targ_err = np.abs(y_targ - targ_pred)

        full_pred = np.full(n_target, np.nan, dtype=np.float64)
        full_raw = np.zeros(n_target, dtype=np.float64)
        full_z = np.zeros(n_target, dtype=np.float64)

        full_pred[targ_idx] = targ_pred
        full_raw[targ_idx] = targ_err
        full_z[targ_idx] = targ_err / robust_scale

        predictions[ch] = full_pred
        raw_residuals[ch] = full_raw
        channel_scores[ch] = full_z
        baseline_rmse[ch] = float(np.sqrt(np.mean(ref_err ** 2)))
        target_rmse[ch] = float(np.sqrt(np.mean(targ_err ** 2)))

    # 4. 聚合多通道異常分數（RMS）並可選做輕微平滑利於軌跡熱圖閱讀
    stacked_z = np.vstack([channel_scores[ch] for ch in channels])
    combined = np.sqrt(np.mean(stacked_z ** 2, axis=0))

    if smooth_scores_window > 1 and len(combined) >= smooth_scores_window:
        kernel = np.ones(smooth_scores_window, dtype=np.float64) / float(smooth_scores_window)
        smoothed = np.convolve(combined, kernel, mode="same")
        # 保留前段 warm-up 為 0
        warmup = eff_look_back + eff_horizon - 1
        smoothed[:warmup] = 0.0
        combined = smoothed

    valid_mask = np.arange(n_target) >= (eff_look_back + eff_horizon - 1)
    valid_scores = combined[valid_mask]
    anomaly_ratio = float(np.mean(valid_scores >= threshold_sigma) * 100.0) if len(valid_scores) > 0 else 0.0

    hotspots = _extract_hotspots(
        target_df=targ_clean,
        scores=combined,
        raw_residuals=raw_residuals,
        channel_scores=channel_scores,
        threshold_sigma=threshold_sigma,
    )

    logger.info(
        "單圈異常分析完成：模型=%s, 目標=%s, 基準=%s -> 評估=%s, 異常比例=%.1f%%, 熱點=%d",
        model_type,
        target_key,
        baseline_label,
        target_label,
        anomaly_ratio,
        len(hotspots),
    )

    return LapAnomalyResult(
        baseline_run_id=baseline_run_id,
        baseline_label=baseline_label,
        target_run_id=target_run_id,
        target_label=target_label,
        model_type=model_type.lower(),
        target_channel=target_key,
        look_back=eff_look_back,
        horizon=eff_horizon,
        use_revin=use_revin,
        threshold_sigma=float(threshold_sigma),
        target_df=targ_clean,
        scores=combined,
        raw_residuals=raw_residuals,
        predictions=predictions,
        channel_scores=channel_scores,
        baseline_rmse=baseline_rmse,
        target_rmse=target_rmse,
        anomaly_ratio=anomaly_ratio,
        hotspots=hotspots,
    )
