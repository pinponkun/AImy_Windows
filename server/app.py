import os
import tempfile
import json
import io
import threading
import queue
import base64
import time
import re
from werkzeug.utils import secure_filename
from datetime import datetime
from flask import Flask, request, jsonify, send_file
from flask_cors import CORS
from flask_socketio import SocketIO, emit
from openai import OpenAI
import requests
from dotenv import load_dotenv
import torch
import numpy as np
from pathlib import Path
from sentence_transformers import SentenceTransformer
import faiss


# --- Silero VADのセットアップ ---
class SileroVAD:
    def __init__(self):
        self.model, self.utils = torch.hub.load(repo_or_dir='snakers4/silero-vad',
                                                 model='silero_vad',
                                                 force_reload=False,
                                                 onnx=True)
        self.reset_states()

    def reset_states(self):
        self.model.reset_states()

    def __call__(self, x):
        speech_prob = self.model(x, 16000).item()
        return speech_prob

vad_iterator = SileroVAD()

# 環境変数の読み込み
load_dotenv()

app = Flask(__name__)
CORS(app)
socketio = SocketIO(app, cors_allowed_origins="*")

# 設定
OPENAI_API_KEY = os.getenv('OPENAI_API_KEY')
VOICEVOX_API_URL = os.getenv('VOICEVOX_API_URL', 'http://voicevox:50021')

client = None
def get_openai_client():
    global client
    if client is None and OPENAI_API_KEY:
        client = OpenAI(api_key=OPENAI_API_KEY)
    return client

# --- RAG関連のセットアップ ---
RAG_DATA_DIR = Path('data/rag_files')
RAG_MINUTES_DIR = Path('data/minutes')
RAG_FILE_PATH = RAG_DATA_DIR / 'rag_document.txt'
rag_model = None
rag_index = None
rag_texts = []

def initialize_rag():
    global rag_model
    print("RAGモデルの読み込みを開始します...")
    try:
        rag_model = SentenceTransformer('all-MiniLM-L6-v2')
        print("RAGモデルの読み込みが完了しました。")
        if RAG_FILE_PATH.exists():
            build_rag_index()
    except Exception as e:
        print(f"RAGモデルの初期化中にエラーが発生しました: {e}")

def build_rag_index():
    global rag_index, rag_texts, rag_model
    if not rag_model:
        print("RAGモデルが初期化されていません。インデックスの構築をスキップします。")
        return
    try:
        print("RAGインデックスの構築を開始します...")
        all_texts = []

        # 1. 議題ファイル (rag_document.txt) を読み込む
        if RAG_FILE_PATH.exists():
            print(f"{RAG_FILE_PATH} から議題を読み込んでいます...")
            with open(RAG_FILE_PATH, 'r', encoding='utf-8') as f:
                content = f.read()
                all_texts.extend([p.strip() for p in content.split('\n') if p.strip()])
        
        # 2. 過去の議事録ファイルを読み込む
        RAG_MINUTES_DIR.mkdir(exist_ok=True)
        print(f"{RAG_MINUTES_DIR} から過去の議事録を読み込んでいます...")
        minute_files = list(RAG_MINUTES_DIR.glob('**/*.txt'))
        for file_path in minute_files:
            print(f"  - {file_path.name} を読み込み中...")
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read()
                all_texts.extend([p.strip() for p in content.split('\n') if p.strip()])

        rag_texts = list(set(all_texts))

        if not rag_texts:
            print("RAG対象のテキストが見つかりませんでした。")
            rag_index = None
            return

        print(f"合計 {len(rag_texts)} 個のテキストチャンクをインデックス化します。")
        embeddings = rag_model.encode(rag_texts, convert_to_tensor=False)
        
        faiss.normalize_L2(embeddings)
        
        index = faiss.IndexFlatIP(embeddings.shape[1])
        index.add(embeddings)
        rag_index = index
        print(f"RAGインデックスの構築が完了しました。")

    except Exception as e:
        print(f"RAGインデックスの構築中にエラーが発生しました: {e}")
        rag_index = None
        rag_texts = []

# ディレクトリ作成
os.makedirs('data/audio', exist_ok=True)
os.makedirs('data/transcripts', exist_ok=True)
os.makedirs('data/summaries', exist_ok=True)
os.makedirs('data/minutes', exist_ok=True)
RAG_DATA_DIR.mkdir(exist_ok=True)

def get_today_folder():
    return datetime.now().strftime("%Y-%m-%d")

def save_audio(audio_content):
    today = get_today_folder()
    audio_dir = f'data/audio/{today}'
    os.makedirs(audio_dir, exist_ok=True)
    filename = f'amy_response_{datetime.now().strftime("%H%M%S_%f")}.wav'
    filepath = os.path.join(audio_dir, filename)
    with open(filepath, 'wb') as f:
        f.write(audio_content)
    return filepath

def save_transcript(text, filename=None):
    today = get_today_folder()
    transcript_dir = f'data/transcripts/{today}'
    os.makedirs(transcript_dir, exist_ok=True)
    if filename is None:
        filename = f'transcript_{datetime.now().strftime("%H%M%S")}.txt'
    filepath = os.path.join(transcript_dir, filename)
    with open(filepath, 'a', encoding='utf-8') as f:
        f.write(f"{datetime.now().strftime('%H:%M:%S')}: {text}\n")
    return filepath

def convert_japanese_numbers(text):
    num_map = str.maketrans('一二三四五六七八九〇１２３４５６７８９０', '12345678901234567890')
    return text.translate(num_map)

def check_derailment_with_gpt(transcribed_text):
    try:
        client = get_openai_client()
        if not client:
            return None

        if not RAG_FILE_PATH.exists():
            print("脱線検知用のRAGファイルが見つかりません。")
            return None

        with open(RAG_FILE_PATH, 'r', encoding='utf-8') as f:
            rag_content = f.read()

        system_prompt = f"""
あなたは会議のファシリテーターです。現在の議題とユーザーの発言を比較し、話が脱線しているかどうかを判定してください。
判定結果は必ず以下のJSON形式で、他のテキストは含めずに出力してください。

{{
  "is_relevant": true | false,
  "reason": "判定理由を簡潔に説明してください。"
}}

現在の議題：
---
{rag_content}
---
"""

        user_prompt = f"""
以下のユーザー発言が、上記の議題と関連性があるかどうかを判定してください。

ユーザー発言：
「{transcribed_text}」

あいさつや相槌は関連性があるとみなしてください。また、会議の進行に関する発言も関連性があるとみなしてください。
エイミーへの呼びかけや、タイマー設定、要約依頼なども関連性があるとみなしてください。
出力は上記のJSON形式でお願いします。
"""

        response = client.chat.completions.create(
            model="gpt-4-turbo",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            max_tokens=150,
            temperature=0.0,
        )
        # レスポンスからJSON部分を抽出する
        response_text = response.choices[0].message.content
        # GPTが余計なテキスト（例: ```json ... ```）を返す可能性を考慮
        json_match = re.search(r'\{.*\}', response_text, re.DOTALL)
        if json_match:
            json_str = json_match.group(0)
            result = json.loads(json_str)
            return result
        else:
            print(f"ChatGPTからのレスポンスにJSONが見つかりませんでした: {response_text}")
            return None

    except Exception as e:
        print(f"ChatGPTによる脱線検知エラー: {e}")
        return None

def check_if_amy_called(transcribed_text):
    try:
        client = get_openai_client()
        if not client:
            return None
        
        system = (
            "あなたは音声起点の命令分類器です。"
            "ユーザー発話から『呼びかけ→意図』を厳格に判定し、"
            "指定のJSONのみを返します。推測や補完は禁止。"
            "分類は ['summary','timekeeper','question','none']。"
            "以下の規則:\n"
            "1) 呼びかけ: ウェイクワード（エイミー/えいみー/エーミー/Amy/アミー/エミリー）"
            " が含まれなければ is_called=false, intent='none'。\n"
            "2) summary: 『要約/まとめ/サマリー/要点』等の明示語がある場合のみ。\n"
            "   例:『エイミー、さっきの議論を要約して』→ summary。\n"
            "3) timekeeper: 『タイマー/ストップウォッチ/延長/一時停止/再開/停止』や "
            " 数量+『分/秒』等の明示語がある場合のみ。なければ timekeeper にしない。\n"
            "4) question: 疑問詞（何/どう/なぜ/いつ/どこ/どれ）/『教えて/ですか/?』など "
            " 明確な問いかけがある場合のみ。\n"
            "5) 上記いずれにも当てはまらない曖昧な指示は 'none' に倒す。\n"
            "6) 出力は厳密なJSONのみ。"
        )

        user = f"""
発話: "{transcribed_text}"

出力JSONスキーマ:
{{
  "is_called": true|false,
  "intent": "summary"|"timekeeper"|"question"|"none",
  "timekeeper_action": "start"|"extend"|"pause"|"resume"|"stop"|null,
  "confidence": 0.0〜1.0,
  "reason": "短い日本語説明（最大20字）"
}}

timekeeper_action 決定規則:
- 「開始/スタート/セット/◯分/測って」→ start
- 「延長/プラス/追加」→ extend
- 「一時停止/止めて」→ pause
- 「再開」→ resume
- 「停止/キャンセル/リセット」→ stop

少数例:
- 「エイミー、3分タイマー」→ is_called=true, intent="timekeeper", action="start"
- 「エイミー、1分延長」→ timekeeper+extend
- 「エイミー、要約して」→ summary
- 「エイミー、次は何をする？」→ question
- 「エイミー」(だけ) → none
- 「ズーミー、まとめ…（文脈不明）」→ none
- 「アミー んー…その…」→ none

必ず上記JSONのみを返してください。
"""

        response = client.chat.completions.create(
            model="gpt-3.5-turbo",
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            max_tokens=200,
            temperature=0.0,
        )
        result = json.loads(response.choices[0].message.content)
        return result
    except Exception as e:
        print(f"エイミー呼び出し判定エラー: {e}")
        return None

def parse_duration_to_seconds(duration_text):
    if not duration_text: return 0
    processed_text = convert_japanese_numbers(duration_text)
    seconds = 0
    minutes_match = re.search(r'(\d+)\s*分(間)?', processed_text)
    if minutes_match:
        seconds += int(minutes_match.group(1)) * 60
    seconds_match = re.search(r'(\d+)\s*秒(間)?', processed_text)
    if seconds_match:
        seconds += int(seconds_match.group(1))
    if not minutes_match and not seconds_match:
        solo_digit_match = re.search(r'(\d+)', processed_text)
        if solo_digit_match:
            seconds += int(solo_digit_match.group(1)) * 60
    return seconds

def generate_amy_response(transcribed_text, result_json):
    try:
        client = get_openai_client()
        if not client: return "申し訳ございませんが、現在システムに問題が発生しています。"
        
        intent = result_json.get('intent')
        prompt = ""

        if intent == "summary":
            # セッションの会話履歴を取得
            session_context = streaming_transcriber.get_session_transcripts()
            if len(session_context) <= 1:
                return "要約するには、もう少し会話の記録が必要です。"
            
            summary_context_text = "\n".join(item['text'] for item in session_context)
            prompt = f"あなたは会議アシスタント「エイミー」です。以下の会議内容の要約を求められています。\n\n会議の文字起こし:\n{summary_context_text}\n\nこの内容を、親しみやすく、簡潔で分かりやすい要約を作成してください。"

        elif intent == "timekeeper":
            action = result_json.get('timekeeper_action')
            seconds = parse_duration_to_seconds(transcribed_text)
            if action == 'start':
                minutes = seconds // 60
                return f"はい、{minutes}分のタイマーを開始します。"
            elif action == 'extend':
                extend_seconds = seconds if seconds > 0 else 60
                minutes = extend_seconds // 60
                return f"承知しました。タイマーを{minutes}分延長します。" if extend_seconds % 60 == 0 else f"承知しました。タイマーを{extend_seconds}秒延長します。"
            elif action == 'pause': return "タイマーを一時停止しました。"
            elif action == 'resume': return "タイマーを再開します。"
            elif action == 'stop': return "タイマーを停止しました。"
            else: return "タイマー操作の指示を認識しましたが、具体的な内容が分かりませんでした。"
        elif intent == "question":
            if rag_index is None or rag_model is None:
                return "申し訳ありません、現在質問にお答えできる状態ではありません。"

            print(f"RAGで質問に回答します: {transcribed_text}")
            
            query_embedding = rag_model.encode([transcribed_text])
            faiss.normalize_L2(query_embedding)
            
            k = 5
            D, I = rag_index.search(query_embedding, k)
            
            context = "以下は、現在の議題や過去の議事録から関連性の高い情報です。"
            retrieved_count = 0
            for i in range(k):
                if I[0][i] != -1:
                    similarity = D[0][i]
                    if similarity > 0.5:
                        context += f"- (関連度: {similarity:.2f}) {rag_texts[I[0][i]]}\n"
                        retrieved_count += 1
            
            if retrieved_count == 0:
                 context += "関連情報は見つかりませんでした。"

            prompt = f"""あなたは会議アシスタント「エイミー」です。ユーザーからの質問に、提供されたコンテキスト情報を基に回答してください。

コンテキスト情報:
{context}

---
ユーザーからの質問:
\"{transcribed_text}\" 

---
上記のコンテキスト情報を最大限活用し、質問に対する回答を生成してください。もしコンテキスト情報に答えがない場合は、「申し訳ありませんが、関連する情報が見つかりませんでした。」と正直に答えてください。
親しみやすく、簡潔な応答をしてください。"""
        else:
            prompt = f"あなたは会議アシスタント「エイミー」です。/n/n発言内容: \"{transcribed_text}\" /n/n親しみやすく、簡潔な応答をしてください。"

        response = client.chat.completions.create(
            model="gpt-3.5-turbo",
            messages=[
                {"role": "system", "content": "あなたは親しみやすい会議アシスタント「エイミー」です。常に丁寧で親しみやすい口調で、簡潔で分かりやすい応答を心がけてください。"},
                {"role": "user", "content": prompt}
            ],
            max_tokens=500,
            temperature=0.7
        )
        ai_response = response.choices[0].message.content
        if intent == "summary": save_summary(ai_response)
        return ai_response
    except Exception as e:
        print(f"エイミー応答生成エラー: {e}")
        return "申し訳ございません。少し調子が悪いようです。"

def save_summary(summary_text):
    today = get_today_folder()
    summary_dir = f'data/summaries/{today}'
    os.makedirs(summary_dir, exist_ok=True)
    filename = f'summary_{datetime.now().strftime("%H%M%S")}.txt'
    filepath = os.path.join(summary_dir, filename)
    with open(filepath, 'w', encoding='utf-8') as f:
        f.write(f"要約作成時刻: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n{summary_text}")
    return filepath

class StreamingTranscriber:
    def __init__(self):
        self.client = None
        self.is_active = False
        self.audio_queue = queue.Queue()
        self.transcript_history = ""
        self.session_transcripts = []
        self.prompt_hint = (
            "出力は純テキストのみ。会話形式にしない。"
            "呼びかけ語（エイミー/えいみー/Amy）は省略・言い換えせず、必ず『エイミー』と表記する。"
            "特に「エイミー、要約して」や「エイミー、タイマー」といった呼びかけを正確に認識してください。"
            "その他、この会議で使われる可能性のある専門用語や固有名詞: (エイミー, 要約)"
        )
        self.irrelevant_count = 0
        self.pending_derailment_count = 0

    def start_streaming(self):
        self.is_active = True
        self.client = get_openai_client()
        if not self.client: return False
        self.session_transcripts.clear() # セッション開始時にクリア
        threading.Thread(target=self._process_audio_stream, daemon=True).start()
        return True

    def stop_streaming(self):
        self.is_active = False

    def add_audio_chunk(self, audio_data):
        if self.is_active: self.audio_queue.put(audio_data)

    def get_session_transcripts(self):
        return self.session_transcripts
    
    def clear_session_transcripts(self):
        self.session_transcripts.clear()

    def _process_audio_stream(self):
        VAD_THRESHOLD = 0.45; MIN_SPEECH_DURATION_MS = 250; MAX_SILENCE_DURATION_MS = 1200; VAD_CHUNK_SIZE = 512
        chunk_buffer = bytearray(); audio_buffer = bytearray(); is_speaking = False; speech_start_time = 0; silence_start_time = 0
        while self.is_active:
            try:
                chunk_buffer.extend(self.audio_queue.get(timeout=0.1));
                while len(chunk_buffer) >= VAD_CHUNK_SIZE * 2:
                    process_chunk_bytes = chunk_buffer[:VAD_CHUNK_SIZE*2]; chunk_buffer = chunk_buffer[VAD_CHUNK_SIZE*2:]
                    audio_np = np.frombuffer(process_chunk_bytes, dtype=np.int16); audio_float32 = audio_np.astype(np.float32) / 32768.0
                    audio_tensor = torch.from_numpy(audio_float32)
                    speech_prob = vad_iterator(audio_tensor)
                    if speech_prob > VAD_THRESHOLD:
                        if not is_speaking:
                            if speech_start_time == 0: speech_start_time = datetime.now().timestamp()
                            if (datetime.now().timestamp() - speech_start_time) * 1000 > MIN_SPEECH_DURATION_MS:
                                is_speaking = True; silence_start_time = 0
                        audio_buffer.extend(process_chunk_bytes)
                    else:
                        speech_start_time = 0
                        if is_speaking:
                            if silence_start_time == 0: silence_start_time = datetime.now().timestamp()
                            if (datetime.now().timestamp() - silence_start_time) * 1000 > MAX_SILENCE_DURATION_MS:
                                if len(audio_buffer) > 16000: self._transcribe_chunk(bytes(audio_buffer))
                                audio_buffer = bytearray(); is_speaking = False; silence_start_time = 0; vad_iterator.reset_states()
            except queue.Empty:
                if is_speaking and len(audio_buffer) > 0: self._transcribe_chunk(bytes(audio_buffer))
                audio_buffer = bytearray(); is_speaking = False; continue
            except Exception as e:
                print(f"音声処理エラー: {e}"); audio_buffer = bytearray(); is_speaking = False

    def _transcribe_chunk(self, audio_data):
        global rag_index, rag_texts, rag_model
        try:
            if len(audio_data) < 16000: return # 1秒未満の音声は無視する
            with tempfile.NamedTemporaryFile(delete=False, suffix='.wav') as temp_file:
                import struct
                sample_rate=16000; num_channels=1; bits_per_sample=16
                temp_file.write(b'RIFF'); temp_file.write(struct.pack('<I', 36 + len(audio_data))); temp_file.write(b'WAVEfmt '); temp_file.write(struct.pack('<I', 16)); temp_file.write(struct.pack('<H', 1)); temp_file.write(struct.pack('<H', num_channels)); temp_file.write(struct.pack('<I', sample_rate)); temp_file.write(struct.pack('<I', sample_rate * num_channels * bits_per_sample // 8)); temp_file.write(struct.pack('<H', num_channels * bits_per_sample // 8)); temp_file.write(struct.pack('<H', bits_per_sample)); temp_file.write(b'data'); temp_file.write(struct.pack('<I', len(audio_data))); temp_file.write(audio_data)
                temp_file_path = temp_file.name
            try:
                with open(temp_file_path, 'rb') as f:
                    combined_prompt = self.prompt_hint + self.transcript_history
                    response = self.client.audio.transcriptions.create(model="whisper-1", file=f, language="ja", prompt=combined_prompt)
                transcribed_text = response.text.strip()
                if transcribed_text and len(transcribed_text) > 1:
                    self.transcript_history += transcribed_text + " "
                    save_transcript(transcribed_text)
                    self.session_transcripts.append({'text': transcribed_text, 'timestamp': datetime.now().isoformat()})
                    
                    # --- 脱線検知ロジック (ChatGPTベース) ---
                    if RAG_FILE_PATH.exists():
                        derailment_result = check_derailment_with_gpt(transcribed_text)
                        
                        print(f"--- 脱線検知デバッグ (ChatGPTベース) ---")
                        print(f"テキスト: {transcribed_text}")

                        if derailment_result:
                            is_relevant = derailment_result.get("is_relevant")
                            reason = derailment_result.get("reason")
                            print(f"関連性: {is_relevant}, 理由: {reason}")

                            if is_relevant is False:
                                self.irrelevant_count += 1
                                print(f"無関係カウント: {self.irrelevant_count}")
                                if self.irrelevant_count >= 3:
                                    print("★★★★★ 脱線を検知しました ★★★★★")
                                    self._send_derailment_alert()
                                    self.irrelevant_count = 0
                            else:
                                # 関連性がある、または判定できなかった場合はカウンターをリセット
                                self.irrelevant_count = 0
                                print("関連あり、または判定不能。カウンターをリセットしました。")
                        else:
                            print("ChatGPTによる脱線検知に失敗しました。")

                        print(f"------------------------------------")

                    result = check_if_amy_called(transcribed_text)
                    socketio.emit('transcription', {'text': transcribed_text, 'timestamp': datetime.now().isoformat(), 'amy_called': result.get('is_called', False) if result else False, 'intent': result.get('intent', 'none') if result else 'none'})

                    if result and result.get('is_called'):
                        intent = result.get('intent')
                        
                        # アクションの実行
                        if intent == 'timekeeper':
                            action = result.get('timekeeper_action')
                            seconds = parse_duration_to_seconds(transcribed_text)
                            
                            if action == 'start' and seconds > 0:
                                minutes = seconds // 60
                                handle_timer_start({'seconds': seconds, 'label': f'{minutes}分タイマー'})
                            elif action == 'extend':
                                extend_seconds = seconds if seconds > 0 else 60
                                handle_timer_extend({'seconds': extend_seconds})
                            elif action == 'pause':
                                handle_timer_pause()
                            elif action == 'resume':
                                handle_timer_resume()
                            elif action == 'stop':
                                handle_timer_stop()

                        # 応答音声の生成
                        threading.Thread(target=self._generate_response, args=(transcribed_text, result), daemon=True).start()
            finally:
                os.unlink(temp_file_path)
        except Exception as e:
            print(f"文字起こしエラー: {e}")

    def _generate_response(self, transcribed_text, result_json):
        try:
            amy_response = generate_amy_response(transcribed_text, result_json)
            self._synthesize_and_emit_audio(amy_response)
        except Exception as e:
            print(f"応答生成エラー: {e}")

    def _synthesize_and_emit_audio(self, text, event='audio_response'):
        try:
            speaker_id = os.getenv('VOICEVOX_SPEAKER_ID', 16)
            speaking_speed = float(os.getenv('VOICEVOX_SPEED', 1.5))
            print(f"--- DEBUG: VOICEVOX ---")
            print(f"SPEAKER_ID: {speaker_id} (Type: {type(speaker_id)})")
            print(f"SPEAKING_SPEED: {speaking_speed} (Type: {type(speaking_speed)})")
            print(f"-----------------------")
            # audio_query を取得
            audio_query_response = requests.post(
                f"{VOICEVOX_API_URL}/audio_query",
                params={'text': text, 'speaker': speaker_id}
            )
            audio_query_response.raise_for_status()

            # JSON を編集して speedScale を変更
            query = audio_query_response.json()
            query["speedScale"] = speaking_speed  # ←ここで話速を反映

            # synthesis に渡す
            synthesis_response = requests.post(
                f"{VOICEVOX_API_URL}/synthesis",
                params={'speaker': speaker_id},
                json=query
            )
            synthesis_response.raise_for_status()

            audio_base64 = base64.b64encode(synthesis_response.content).decode('utf-8')
            socketio.emit(event, {'audio_data': audio_base64, 'text': text, 'timestamp': datetime.now().isoformat()})
        except Exception as e:
            print(f"音声合成エラー: {e}")

    def _send_derailment_alert(self):
        alert_text = "話が脱線しているようです。議題に戻りましょう。"
        try:
            self._synthesize_and_emit_audio(alert_text, event='derailment_alert')
        except Exception as e:
            print(f"脱線警告の送信に失敗しました: {e}")

    def _send_derailment_warning_alert(self):
        alert_text = "話が逸れている可能性があります。ご注意ください。"
        try:
            self._synthesize_and_emit_audio(alert_text, event='derailment_alert')
        except Exception as e:
            print(f"脱線可能性の警告送信に失敗しました: {e}")

streaming_transcriber = StreamingTranscriber()
timer_thread = None

class TimerThread(threading.Thread):
    def __init__(self, seconds, label):
        super().__init__(); self.daemon = True; self.remaining = seconds; self.label = label; self.total_seconds = seconds
        self.eighty_percent_warning_sent = False; self._stop_event = threading.Event(); self._pause_event = threading.Event()
    def run(self):
        self._pause_event.set()
        while self.remaining > 0 and not self._stop_event.is_set():
            self._pause_event.wait()
            if not self.eighty_percent_warning_sent and self.remaining <= self.total_seconds * 0.2:
                try:
                    warning_message = "残り時間が少なくなってきています。結論をお願いします。"
                    streaming_transcriber._synthesize_and_emit_audio(warning_message)
                except Exception as e: print(f"80%警告の音声合成エラー: {e}")
                self.eighty_percent_warning_sent = True
            socketio.emit('timer_tick', {'remaining': self.remaining, 'total': self.total_seconds, 'label': self.label, 'isPaused': not self._pause_event.is_set()})
            time.sleep(1); self.remaining -= 1
        if not self._stop_event.is_set():
            socketio.emit('timer_finished', {'label': self.label})
            try: streaming_transcriber._synthesize_and_emit_audio("時間です。次に進みましょう。")
            except Exception as e: print(f"タイマー終了時の音声合成エラー: {e}")
    def stop(self): self._stop_event.set()
    def pause(self): self._pause_event.clear()
    def resume(self): self._pause_event.set()
    def extend(self, seconds):
        self.remaining += seconds; self.total_seconds += seconds
        if self.remaining > self.total_seconds * 0.2: self.eighty_percent_warning_sent = False

@socketio.on('connect')
def handle_connect(): print('クライアントが接続しました'); emit('connected', {'status': 'success'})
@socketio.on('disconnect')
def handle_disconnect(): print('クライアントが切断しました'); streaming_transcriber.stop_streaming()
@socketio.on('start_streaming')
def handle_start_streaming(): success = streaming_transcriber.start_streaming(); emit('streaming_started', {'status': 'success' if success else 'error'})
@socketio.on('stop_streaming')
def handle_stop_streaming(): streaming_transcriber.stop_streaming(); emit('streaming_stopped', {'status': 'success'})
@socketio.on('audio_chunk')
def handle_audio_chunk(data):
    try: streaming_transcriber.add_audio_chunk(base64.b64decode(data['audio_data']))
    except Exception as e: print(f"音声チャンク処理エラー: {e}")

@app.route('/upload_rag_file', methods=['POST'])
def upload_rag_file():
    if 'file' not in request.files:
        return jsonify({'error': 'No file part'}), 400
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'No selected file'}), 400
    if file and file.filename.endswith('.txt'):
        try:
            RAG_DATA_DIR.mkdir(exist_ok=True)
            file.save(RAG_FILE_PATH)
            print(f"RAGファイルが {RAG_FILE_PATH} に保存されました。")
            # ファイルが保存された直後にインデックスを構築
            build_rag_index()
            return jsonify({'message': f'{file.filename} がアップロードされ、インデックスが構築されました。'})
        except Exception as e:
            print(f"RAGファイルの保存またはインデックス構築中にエラー: {e}")
            return jsonify({'error': 'ファイルの処理中にエラーが発生しました。'}), 500
    return jsonify({'error': 'Invalid file type'}), 400

@app.route('/upload_minutes', methods=['POST'])
def upload_minutes():
    if 'files' not in request.files:
        return jsonify({'error': 'No file part'}), 400
    
    files = request.files.getlist('files')
    if not files or all(f.filename == '' for f in files):
        return jsonify({'error': 'No selected files'}), 400

    uploaded_filenames = []
    upload_dir = RAG_MINUTES_DIR / 'uploaded'
    upload_dir.mkdir(exist_ok=True)

    for file in files:
        if file and file.filename.endswith('.txt'):
            try:
                original_filename = secure_filename(file.filename)
                timestamp = datetime.now().strftime("%Y%m%d%H%M%S%f")
                new_filename = f"{timestamp}_{original_filename}"
                filepath = upload_dir / new_filename
                file.save(filepath)
                uploaded_filenames.append(new_filename)
                print(f"議事録ファイルが {filepath} に保存されました。")
            except Exception as e:
                print(f"議事録ファイル {file.filename} の保存中にエラー: {e}")
                return jsonify({'error': f'ファイルの処理中にエラーが発生しました: {file.filename}'}), 500
        else:
            print(f"無効なファイル形式またはファイルがありません: {file.filename}")

    if not uploaded_filenames:
        return jsonify({'error': '有効なファイルがアップロードされませんでした。'}), 400

    build_rag_index()
    
    return jsonify({'message': f'{len(uploaded_filenames)} 個の議事録がアップロードされ、インデックスが再構築されました。', 'uploaded_files': uploaded_filenames})

@socketio.on('timer_start')
def handle_timer_start(data):
    global timer_thread
    if timer_thread and timer_thread.is_alive(): timer_thread.stop()
    seconds = data.get('seconds', 0); label = data.get('label', 'タイマー')
    if seconds > 0: timer_thread = TimerThread(seconds, label); timer_thread.start()

@socketio.on('timer_pause')
def handle_timer_pause():
    if timer_thread and timer_thread.is_alive(): timer_thread.pause()

@socketio.on('timer_resume')
def handle_timer_resume():
    if timer_thread and timer_thread.is_alive(): timer_thread.resume()

@socketio.on('timer_stop')
def handle_timer_stop():
    global timer_thread
    if timer_thread and timer_thread.is_alive():
        timer_thread.stop(); timer_thread = None
        socketio.emit('timer_tick', {'remaining': 0, 'total': 0, 'label': ''})

@socketio.on('timer_extend')
def handle_timer_extend(data):
    if timer_thread and timer_thread.is_alive(): timer_thread.extend(data.get('seconds', 60))

def generate_minutes(label, items):
    """
    議事録を生成し、ファイルに保存する。
    LLMによる要約と、会話の全記録の両方を含める。
    """
    today = get_today_folder()
    minutes_dir = f'data/minutes/{today}'
    os.makedirs(minutes_dir, exist_ok=True)

    # 日本語(漢字/ひらがな/カタカナ)と英数、_,.,- を許可
    safe_label = re.sub(r'[^0-9A-Za-z._぀-ゟ゠-ヿ一-鿿-]+', '', label)
    if not safe_label:
        safe_label = "議題"  # すべて削られて空になった時の保険

    filename = f'{datetime.now().strftime("%H%M%S")}_{safe_label}.txt'
    filepath = os.path.join(minutes_dir, filename)

    # タイムスタンプ付きの完全な文字起こしを作成
    full_transcript = "\n".join(f"[{item.get('timestamp', '')}] {item.get('text', '')}" for item in items)
    
    client = get_openai_client()
    llm_summary = ""

    if client:
        try:
            prompt = f"""あなたは優秀な会議書記です。以下の会議の文字起こしから、要点をまとめてください。

議題: {label}

会議の文字起こし:
{full_transcript}

---

以下の形式で、要約、決定事項、およびアクションアイテムを抽出してください。

# {label} 議事録

## 要約
会議の要点を簡潔に。

## 決定事項
- 箇条書きで列挙（推測はしない）

## アクションアイテム
- [担当者] タスク内容
  - 期日は **議事録内に明示された絶対日付（例: 2025-08-26, 8/26, 2025年8月26日）** が
    **そのまま文字列として登場した場合にのみ** 最後に `(期日: <原文の表記>)` を付ける。
  - 相対的・曖昧な表現（例: 来週・今月中・できるだけ早く・目安）は **期日を一切書かない**。
  - モデルの推測や補完で期日を **絶対に作らない**。該当しなければ期日は何も記載しない。
"""
            response = client.chat.completions.create(
                model="gpt-4-turbo",
                messages=[
                    {"role": "system", "content": "あなたは、会議の文字起こしを要約し、構造化された議事録を作成する専門家です。事実以外の補完や推測は禁じます。"},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.1,
            )
            llm_summary = response.choices[0].message.content
        except Exception as e:
            print(f"LLMによる議事録生成エラー: {e}")
            llm_summary = f"# {label} 議事録\n\n## 要約\n(AIによる要約の生成に失敗しました)"
    else:
        llm_summary = f"# {label} 議事録\n\n## 要約\n(AIが設定されていないため、要約は生成されませんでした)"

    # AIによる要約と、会話の全記録を結合して最終的なファイル内容を作成
    file_content = f"""
{llm_summary}

---
会話の全記録
{full_transcript}
"""

    with open(filepath, 'w', encoding='utf-8') as f:
        f.write(file_content)

    return filepath, filename

@app.route('/minutes/<path:date>/<path:filename>')
def download_minute(date, filename):
    minutes_dir = os.path.join('data', 'minutes', date)
    safe_path = os.path.abspath(os.path.join(minutes_dir, filename))
    if not safe_path.startswith(os.path.abspath(minutes_dir)): return "Invalid path", 400
    return send_file(safe_path, as_attachment=True)

@socketio.on('agenda_close')
def handle_agenda_close(data):
    label = data.get('label', '無題の議題')
    # フロントの items を使わず、サーバ保持の全ログを採用
    items = streaming_transcriber.get_session_transcripts()
    if not items:
        return
    filepath, filename = generate_minutes(label, items)
    streaming_transcriber.clear_session_transcripts()  # 議事録生成後にクリア
    global timer_thread
    if timer_thread and timer_thread.is_alive():
        timer_thread.stop(); timer_thread = None
        socketio.emit('timer_tick', {'remaining': 0, 'total': 0, 'label': ''})
    today = get_today_folder()
    url = f'/minutes/{today}/{filename}'
    counts = {'transcripts': len(items)}
    socketio.emit('agenda_ready', {'url': url, 'filename': filename, 'counts': counts})

@socketio.on('agenda_reset')
def handle_agenda_reset():
    print("クライアントからの要求により、次の議題の準備をします。")
    streaming_transcriber.clear_session_transcripts()

@app.route('/health', methods=['GET'])
def health_check():
    def check_voicevox_health():
        try: return requests.get(f"{VOICEVOX_API_URL}/version", timeout=2).status_code == 200
        except: return False
    return jsonify({'status': 'healthy', 'services': {'whisper': bool(OPENAI_API_KEY), 'chatgpt': bool(OPENAI_API_KEY), 'voicevox': check_voicevox_health()}})

@app.route('/stats', methods=['GET'])
def get_stats():
    today = get_today_folder()
    transcript_dir = f'data/transcripts/{today}'
    audio_dir = f'data/audio/{today}'
    summary_dir = f'data/summaries/{today}'
    stats = {'transcripts': len(os.listdir(transcript_dir)) if os.path.exists(transcript_dir) else 0, 'audio_files': len(os.listdir(audio_dir)) if os.path.exists(audio_dir) else 0, 'summaries': len(os.listdir(summary_dir)) if os.path.exists(summary_dir) else 0}
    return jsonify(stats)


# アプリケーション起動時にRAGを初期化
initialize_rag()

if __name__ == '__main__':
    socketio.run(app, host='0.0.0.0', port=8000, debug=False, allow_unsafe_werkzeug=True)
