FROM python:3.10-slim

WORKDIR /app

# 基本ライブラリと必要ツールをインストール
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    ffmpeg \
    curl \
    && rm -rf /var/lib/apt/lists/*

# 依存ライブラリを先にインストール
COPY requirements.txt .

# pipを最新化し、CPU版のPyTorch + torchaudioを明示的にインストール
RUN pip install --no-cache-dir --upgrade pip \
 && pip install --no-cache-dir \
      torch==2.1.1 \
      torchaudio==2.1.1 \
      --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir -r requirements.txt

# RAGモデルをビルド時にキャッシュ
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')"

# アプリ本体をコピー
COPY . .

# ポート解放
EXPOSE 8000

# 実行コマンド
CMD ["gunicorn", "--workers", "1", "--worker-class", "eventlet", "-b", "0.0.0.0:8000", "app:app"]
