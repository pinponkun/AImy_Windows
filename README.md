# Zoom Bot with AI Assistant（エイミー）

リアルタイム音声認識とAIアシスタント「エイミー」を搭載したZoom会議サポートシステム

## 🎯 機能概要

### 主要機能
- **リアルタイム音声認識**: Whisper APIを使用したストリーミング文字起こし
- **AIアシスタント "エイミー"**: 特定のキーワード（エイミー）に反応し、ChatGPTが文脈に応じた応答を生成
- **音声合成**: VOICEVOXによる自然な日本語での音声応答
- **会議内容の自動記録**:
    - **文字起こし**: 会議中の会話をリアルタイムでテキスト化し、保存
    - **議事録生成**: 会議終了後、文字起こしデータを基に整形された議事録を自動作成
    - **会議サマリー**: 議事録から重要なポイントを抽出し、簡潔な要約を生成
- **RAG (Retrieval-Augmented Generation)**: `data/rag_files`に格納されたドキュメントを事前学習し、それらの情報を基に関連性の高い応答を生成
- **会議自動化**: AutoHotkeyを利用し、Zoom会議への自動参加・退室を実現 (Windows専用)

### システム構成
- **クライアント**: React + Socket.IO（ローカル実行）
- **サーバー**: Flask + Socket.IO（Docker実行）
- **Zoomコントローラー**: Node.js + AutoHotkey (ローカル実行)
- **音声取得**: 仮想オーディオデバイス経由でZoom音声を取得

---

## 🏗️ システム構成図

```mermaid
graph TD
    subgraph "ユーザーのPC (Windows)"
        User([👤 ユーザー]) -- "操作" --> Browser["🌐 Browser (React App)"];

        subgraph "音声のルーティング"
            ZoomApp[Zoom.us アプリ] -- "会議の音声" --> VirtualAudio["🎤 仮想オーディオデバイス"];
            VirtualAudio -- "音声をキャプチャ" --> Browser;
        end

        Browser -- "POST /zoom/..." --> ZoomController["🤖 Zoom Controller (Node.js on Port 3001)"];
        ZoomController -- "スクリプト実行" --> AutoHotkey["⌨️ AutoHotkey"];
        AutoHotkey -- "ウィンドウ操作" --> ZoomApp;
    end

    subgraph "サーバー (Docker)"
        Browser -- "WebSocket接続 & 音声送信" --> FlaskApp["🐍 Flask App (app.py on Port 8000)"];
        FlaskApp -- "文字起こし/AI応答を返却" --> Browser;

        FlaskApp -- "テキスト→音声" --> VoiceVox["🗣️ VoiceVox (Port 50021)"];
        VoiceVox -- "音声データ(.wav)" --> FlaskApp;
        FlaskApp -- "各種ファイルを保存" --> DataVolume[("💾 Data Volume")];
    end

    subgraph "外部API"
        FlaskApp -- "音声→文字 / 応答生成" --> OpenAI["🤖 OpenAI API"];
    end

    classDef client fill:#e3f2fd,stroke:#42a5f5,stroke-width:2px;
    classDef server fill:#e8f5e9,stroke:#66bb6a,stroke-width:2px;
    classDef external fill:#fffde7,stroke:#ffca28,stroke-width:2px;
    class User,Browser,ZoomApp,VirtualAudio,ZoomController,AutoHotkey client;
    class FlaskApp,VoiceVox,DataVolume server;
    class OpenAI external;
```

---

## 🛠️ 技術スタック

```mermaid
graph LR
    subgraph "フロントエンド (Client)"
        React["React.js"];
        SocketIO_Client["Socket.IO Client"];
        Axios["Axios"];
    end

    subgraph "バックエンド (Server)"
        Docker["Docker / Docker Compose"];
        Python["Python"];
        Gunicorn["Gunicorn"];
        Flask["Flask"];
        SocketIO_Server["Flask-SocketIO"];
        subgraph "AI & 音声処理"
            PyTorch["PyTorch / torchaudio"];
            ONNX["ONNX Runtime (for VAD)"];
            S_Transformers["Sentence-Transformers (for RAG)"];
            FAISS["FAISS (for RAG)"];
        end
    end
    
    subgraph "Zoom連携 (Windows)"
        NodeJS["Node.js"];
        Express["Express.js"];
        AutoHotkey["AutoHotkey"];
    end

    subgraph "外部・連携サービス"
        OpenAI_API["OpenAI API (Whisper, GPT)"];
        VoiceVox_Engine["VOICEVOX (音声合成)"];
        VirtualAudio_Tool["仮想オーディオデバイス"];
    end

    React --> Flask;
    Flask --> OpenAI_API;
    Flask --> VoiceVox_Engine;
    React -- HTTP --> NodeJS;
    NodeJS --> AutoHotkey;
```

---

## 🚀 クイックスタート

### 1. 事前準備 (必須)

  - **OS**: Windows
  - **Node.js**: v18.x 以上
  - **Docker** & **Docker Compose**
  - **AutoHotkey**: [公式サイト](https://www.autohotkey.com/)からv2をインストール
  - **仮想オーディオデバイス**: [VB-CABLE](https://vb-audio.com/Cable/)などをインストール

### 2. セットアップ

```bash
# プロジェクトをクローン
git clone <repository-url>
cd <project-directory>

# .envファイルを作成し、.env.exampleの内容をコピー
copy .env.example .env
```

`.env`ファイルに以下の内容を記述します。

```env
# OpenAIのAPIキー
OPENAI_API_KEY="sk-..."

# Zoom会議の情報 (AutoHotkeyが使用)
ZOOM_MEETING_ID="1234567890"
ZOOM_PASSWORD="yourpassword"
```

### 3. システムの起動

#### サーバー (Docker)

```bash
cd server
docker-compose up --build -d
```

#### Zoomコントローラー (Node.js)

```bash
# プロジェクトのルートディレクトリに戻る
cd ..
cd zoom-controller
npm install
node server.js
```

#### クライアント (React)

```bash
# プロジェクトのルートディレクトリに戻る
cd ..
cd client
npm install
npm start
```

ブラウザで `http://localhost:3000` が自動的に開きます。

### 4. 各種設定

  - **Windows サウンド設定**: 
    - 「設定 > システム > サウンド」を開きます。
    - **出力デバイス**に「CABLE Input (VB-Audio Virtual Cable)」を選択します。
  - **Zoom 音声設定**: 
    - Zoom会議に参加後、オーディオ設定を開きます。
    - **スピーカー**に「CABLE Input (VB-Audio Virtual Cable)」を選択します。

---

## 📁 プロジェクト構造

```
app/
├── client/                 # フロントエンド（React）
│   ├── public/
│   │   ├── audio-processor.js # 音声処理Worklet
│   │   └── index.html
│   ├── src/
│   │   ├── App.js           # メインアプリケーション
│   │   └── ...
│   └── package.json
├── server/                 # バックエンド（Docker）
│   ├── app.py              # Flask + Socket.IOサーバー
│   ├── docker-compose.yml  # Docker設定
│   └── Dockerfile
├── zoom-controller/        # Zoom操作 (Node.js + AutoHotkey)
│   ├── server.js           # Expressサーバー
│   ├── package.json
│   └── scripts/
│       ├── join_zoom.ahk   # Zoom参加スクリプト
│       └── leave_zoom.ahk  # Zoom退出スクリプト
├── data/                   # データ保存ディレクトリ（自動生成）
│   ├── audio/              # 録音された音声ファイル (.wav)
│   ├── transcripts/        # 文字起こしテキスト (.txt)
│   ├── minutes/            # 生成された議事録 (.md)
│   ├── summaries/          # 生成された要約 (.md)
│   └── rag_files/          # RAG機能で参照する外部ドキュメント
└── .env.example            # 環境変数ファイル例
```

---

## 🎮 使用方法

1.  **システム起動確認**: Web UIの「状態」タブで、すべてのサービスが緑色（接続済み）になっていることを確認します。
2.  **音声認識開始**: 「制御」タブの「開始」ボタンをクリックすると、リアルタイム文字起こしが始まります。
3.  **エイミー呼び出し**: 会話中に「エイミー」と呼びかけると、AIが応答テキストを生成し、音声で再生します。
    - `data/rag_files`にドキュメントを入れておくと、その内容を踏まえた応答が可能です。
4.  **Zoom会議操作**: 「Zoom会議」セクションのボタンから、会議への自動参加・退室が可能です。
5.  **成果物の確認**: 会議が終了し、処理が完了すると`data`ディレクトリ以下に議事録や要約が保存されます。

---

## 🔍 トラブルシューティング

#### 音声が認識されない

  - **仮想オーディオデバイス設定**: WindowsとZoomの両方で、音声出力が仮想デバイスに設定されているか確認してください。
  - **ブラウザのマイク権限**: `localhost:3000`に対してマイクへのアクセスが許可されているか確認してください。

#### Docker接続エラー (`ERR_CONNECTION_REFUSED`)

  - **Dockerデーモン**: Docker Desktopが起動しているか確認してください。
  - **コンテナログ**: `cd server && docker-compose logs -f` を実行し、エラーが出ていないか確認してください。

#### Zoomが操作されない

  - **AutoHotkey**: AutoHotkey (v2)がインストールされているか確認してください。
  - **Zoomコントローラー**: `zoom-controller`サーバーが起動しているか確認してください。

---
# AImy_Windows
