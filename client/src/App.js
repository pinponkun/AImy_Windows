import React, { useState, useEffect, useRef } from 'react';
import axios from 'axios';
import io from 'socket.io-client';
import { Mic, MicOff, Phone, PhoneOff, Settings, Activity, Users, MessageCircle, Volume2, RotateCcw, Clock, Play, Pause, Plus, X, FileText, UploadCloud } from 'lucide-react';
import './index.css';

// サーバーURLとSocketインスタンスをコンポーネントの外で一度だけ定義
const SERVER_URL = 'http://localhost:8000';
const socket = io(SERVER_URL, {
  reconnectionAttempts: 5,
  reconnectionDelay: 2000,
});

const App = () => {
  // 状態管理
  const [isStreaming, setIsStreaming] = useState(false);
  const [isConnected, setIsConnected] = useState(false);
  const [connectionStatus, setConnectionStatus] = useState({ server: false, whisper: false, chatgpt: false, voicevox: false });
  const [stats, setStats] = useState({ transcripts: 0, audio_files: 0, summaries: 0 });
  const [transcriptions, setTranscriptions] = useState([]);
  const [audioDevices, setAudioDevices] = useState([]);
  const [selectedDevice, setSelectedDevice] = useState('');
  const [activeTab, setActiveTab] = useState('control');
  const [showSettings, setShowSettings] = useState(false);
  const [timerData, setTimerData] = useState({ remaining: 0, total: 1, label: '', isActive: false, isPaused: false });
  const [customTimerInput, setCustomTimerInput] = useState(10);
  const [flash, setFlash] = useState(false);
  const [ragFile, setRagFile] = useState(null);
  const [uploadStatus, setUploadStatus] = useState('');
  const [minutesFiles, setMinutesFiles] = useState([]);
  const [minutesUploadStatus, setMinutesUploadStatus] = useState('');

  // Refの管理
  const streamRef = useRef(null);
  const audioContextRef = useRef(null);
  const processorRef = useRef(null);
  const sourceRef = useRef(null);
  const isBotSpeakingRef = useRef(false);
  const inputFileRef = useRef(null); // 議題ファイル用
  const minutesInputFileRef = useRef(null); // 議事録ファイル用

  const playChime = () => {
    const audioContext = new (window.AudioContext || window.webkitAudioContext)();
    if (!audioContext) return;
    const oscillator = audioContext.createOscillator();
    const gainNode = audioContext.createGain();
    oscillator.connect(gainNode);
    gainNode.connect(audioContext.destination);
    oscillator.type = 'sine';
    oscillator.frequency.setValueAtTime(880, audioContext.currentTime);
    gainNode.gain.setValueAtTime(0.5, audioContext.currentTime);
    gainNode.gain.exponentialRampToValueAtTime(0.0001, audioContext.currentTime + 1);
    oscillator.start(audioContext.currentTime);
    oscillator.stop(audioContext.currentTime + 1);
  };

  useEffect(() => {
    // --- イベントリスナーの定義 ---
    const onConnect = () => { console.log('Socket.IO connected'); setIsConnected(true); };
    const onDisconnect = () => { console.log('Socket.IO disconnected'); setIsConnected(false); };

    const onTranscription = (data) => {
      const newTranscription = { ...data, id: Date.now(), timestamp: new Date().toLocaleTimeString(), type: 'human' };
      setTranscriptions(prev => [newTranscription, ...prev.slice(0, 19)]);
    };

    const onAudioResponse = (data) => {
      const newResponse = { id: Date.now(), text: data.text, timestamp: new Date().toLocaleTimeString(), type: 'bot' };
      setTranscriptions(prev => [newResponse, ...prev.slice(0, 19)]);
      if (data.audio_data) {
        playAudioResponse(data.audio_data);
      }
    };

    const onTimerTick = (data) => { setTimerData({ ...data, isActive: true, isPaused: data.isPaused }); };

    const onTimerFinished = (data) => {
      setTimerData({ remaining: 0, total: 1, label: '', isActive: false, isPaused: false });
      setTranscriptions(prev => [{ id: Date.now(), text: `⏰ セクション終了: ${data.label}`, timestamp: new Date().toLocaleTimeString(), type: 'system' }, ...prev.slice(0, 19)]);
      playChime();
      setFlash(true);
      setTimeout(() => setFlash(false), 1000);
    };

    const onAgendaReady = (data) => {
      console.log('Agenda ready:', data);
      const { url, filename } = data;
      const link = document.createElement('a');
      link.href = SERVER_URL + url;
      link.setAttribute('download', filename);
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      setTranscriptions([]);
      socket.emit('agenda_reset');
      setTranscriptions(prev => [{ id: Date.now(), text: `✅ 議事録「${filename}」を作成しました。`, timestamp: new Date().toLocaleTimeString(), type: 'system' }, ...prev.slice(0, 19)]);
    };

    const onDerailmentAlert = (data) => {
      const newAlert = { id: Date.now(), text: data.text, timestamp: new Date().toLocaleTimeString(), type: 'system' };
      setTranscriptions(prev => [newAlert, ...prev.slice(0, 19)]);
      if (data.audio_data) {
        playAudioResponse(data.audio_data);
      }
      setFlash(true);
      setTimeout(() => setFlash(false), 1000);
    };

    // --- リスナーの登録 ---
    socket.on('connect', onConnect);
    socket.on('disconnect', onDisconnect);
    socket.on('transcription', onTranscription);
    socket.on('audio_response', onAudioResponse);
    socket.on('timer_tick', onTimerTick);
    socket.on('timer_finished', onTimerFinished);
    socket.on('agenda_ready', onAgendaReady);
    socket.on('derailment_alert', onDerailmentAlert);

    // --- 初期化処理 ---
    checkServerConnection();
    fetchStats();
    getAudioDevices();
    const interval = setInterval(() => {
      checkServerConnection();
      fetchStats();
    }, 10000);

    // --- クリーンアップ ---
    return () => {
      clearInterval(interval);
      socket.off('connect', onConnect);
      socket.off('disconnect', onDisconnect);
      socket.off('transcription', onTranscription);
      socket.off('audio_response', onAudioResponse);
      socket.off('timer_tick', onTimerTick);
      socket.off('timer_finished', onTimerFinished);
      socket.off('agenda_ready', onAgendaReady);
      socket.off('derailment_alert', onDerailmentAlert);
    };
  }, []);

  const checkServerConnection = async () => {
    try {
      const response = await axios.get(`${SERVER_URL}/health`);
      setConnectionStatus({ server: true, whisper: response.data.services.whisper, chatgpt: response.data.services.chatgpt, voicevox: response.data.services.voicevox });
      setIsConnected(true);
    } catch (error) {
      setConnectionStatus({ server: false, whisper: false, chatgpt: false, voicevox: false });
      setIsConnected(false);
    }
  };

  const fetchStats = async () => {
    try {
      const response = await axios.get(`${SERVER_URL}/stats`);
      setStats(response.data);
    } catch (error) {
      console.error('統計情報の取得に失敗:', error);
    }
  };

  const playAudioResponse = async (base64AudioData) => {
    try {
      const byteCharacters = atob(base64AudioData);
      const byteNumbers = new Array(byteCharacters.length);
      for (let i = 0; i < byteCharacters.length; i++) {
        byteNumbers[i] = byteCharacters.charCodeAt(i);
      }
      const byteArray = new Uint8Array(byteNumbers);
      const audioBlob = new Blob([byteArray], { type: 'audio/wav' });
      const audioUrl = URL.createObjectURL(audioBlob);
      const audio = new Audio(audioUrl);
      isBotSpeakingRef.current = true;
      audio.onended = () => {
        setTimeout(() => {
          isBotSpeakingRef.current = false;
        }, 500); // 500msのクールダウン
      };
      await audio.play();
      setTimeout(() => URL.revokeObjectURL(audioUrl), 1000);
    } catch (error) {
      console.error('音声再生エラー:', error);
      isBotSpeakingRef.current = false;
    }
  };

  const getAudioDevices = async () => {
    try {
      await navigator.mediaDevices.getUserMedia({ audio: true });
      const devices = await navigator.mediaDevices.enumerateDevices();
      const audioInputDevices = devices.filter(d => d.kind === 'audioinput');
      const prefer = (label = '') => /vb|cable|virtual/i.test(label);
      audioInputDevices.sort((a, b) => (prefer(b.label) - prefer(a.label)));
      setAudioDevices(audioInputDevices);
      if (!selectedDevice && audioInputDevices.length > 0) {
        setSelectedDevice(audioInputDevices[0].deviceId);
      }
    } catch (error) {
      console.error('音声デバイスの取得に失敗:', error);
    }
  };

  const toggleStreaming = () => {
    if (isStreaming) {
      stopStreamingRecording();
    } else {
      startStreamingRecording();
    }
  };

  const startStreamingRecording = async () => {
    if (!selectedDevice) {
      alert('音声デバイスが選択されていません。');
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { deviceId: { exact: selectedDevice }, sampleRate: 16000, channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: false } });
      streamRef.current = stream;
      socket.emit('start_streaming');
      audioContextRef.current = new AudioContext({ sampleRate: 16000 });
      await audioContextRef.current.audioWorklet.addModule('/audio-processor.js');
      sourceRef.current = audioContextRef.current.createMediaStreamSource(stream);
      processorRef.current = new AudioWorkletNode(audioContextRef.current, 'audio-processor');
      processorRef.current.port.onmessage = (event) => {
        if (isBotSpeakingRef.current) {
          return;
        }
        const audioData = event.data;
        const int16Data = new Int16Array(audioData.length);
        for (let i = 0; i < audioData.length; i++) {
          int16Data[i] = Math.max(-1, Math.min(1, audioData[i])) * 0x7FFF;
        }
        const uint8Data = new Uint8Array(int16Data.buffer);
        const base64Data = btoa(String.fromCharCode.apply(null, uint8Data));
        socket.emit('audio_chunk', { audio_data: base64Data });
      };
      sourceRef.current.connect(processorRef.current);
      // processorRef.current.connect(audioContextRef.current.destination);
      setIsStreaming(true);
    } catch (error) {
      console.error('ストリーミング開始エラー:', error);
      alert('音声の取得に失敗しました: ' + error.message);
    }
  };

  const stopStreamingRecording = () => {
    if (streamRef.current) {
      streamRef.current.getTracks().forEach(track => track.stop());
    }
    if (processorRef.current) {
      processorRef.current.port.onmessage = null;
      processorRef.current.disconnect();
    }
    if(sourceRef.current) {
      sourceRef.current.disconnect();
    }
    if (audioContextRef.current && audioContextRef.current.state !== 'closed') {
      audioContextRef.current.close();
    }
    socket.emit('stop_streaming');
    setIsStreaming(false);
    streamRef.current = null;
    audioContextRef.current = null;
    processorRef.current = null;
    sourceRef.current = null;
  };

  const handleRagFileUpload = async () => {
    if (!ragFile) {
      setUploadStatus('ファイルを選択してください。');
      return;
    }
    const formData = new FormData();
    formData.append('file', ragFile);
    setUploadStatus('アップロード中...');
    try {
      const response = await axios.post(`${SERVER_URL}/upload_rag_file`, formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });
      setUploadStatus(`✅ ${response.data.message}`);
      setRagFile(null);
      if (inputFileRef.current) {
        inputFileRef.current.value = null;
      }
    } catch (error) {
      setUploadStatus(`❌ アップロード失敗: ${error.response?.data?.error || error.message}`);
    }
  };

  const handleMinutesFileUpload = async () => {
    if (minutesFiles.length === 0) {
      setMinutesUploadStatus('ファイルを選択してください。');
      return;
    }
    const formData = new FormData();
    minutesFiles.forEach(file => {
      formData.append('files', file); // 'files' はバックエンドの期待するフィールド名
    });
    setMinutesUploadStatus('アップロード中...');
    try {
      const response = await axios.post(`${SERVER_URL}/upload_minutes`, formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });
      setMinutesUploadStatus(`✅ ${response.data.message}`);
      setMinutesFiles([]); // アップロード後ファイルをクリア
      if (minutesInputFileRef.current) {
        minutesInputFileRef.current.value = null; // input要素の値をクリア
      }
    } catch (error) {
      setMinutesUploadStatus(`❌ アップロード失敗: ${error.response?.data?.error || error.message}`);
    }
  };

  const joinZoomMeeting = async () => {
    try { await axios.post('http://localhost:3001/zoom/join'); alert('Zoom会議に参加しました'); } catch (error) { alert('会議参加に失敗しました: ' + error.message); }
  };

  const leaveZoomMeeting = async () => {
    try { await axios.post('http://localhost:3001/zoom/leave'); alert('Zoom会議から退室しました'); } catch (error) { alert('会議退室に失敗しました: ' + error.message); }
  };

  const startTimer = (minutes, label) => {
    const seconds = minutes * 60;
    socket.emit('timer_start', { seconds, label });
    setTimerData({ remaining: seconds, total: seconds, label, isActive: true, isPaused: false });
  };

  const pauseTimer = () => { socket.emit('timer_pause'); setTimerData(prev => ({ ...prev, isPaused: true })); };
  const resumeTimer = () => { socket.emit('timer_resume'); setTimerData(prev => ({ ...prev, isPaused: false })); };
  const stopTimer = () => { socket.emit('timer_stop'); setTimerData({ remaining: 0, total: 1, label: '', isActive: false, isPaused: false }); };
  const extendTimer = () => { socket.emit('timer_extend', { seconds: 60 }); };

  const handleAgendaClose = () => {
    const label = window.prompt("この議題のラベルを入力してください:", "議題のまとめ");
    if (label && transcriptions.length > 0) {
      const humanTranscriptions = transcriptions.filter(item => item.type === 'human');
      socket.emit('agenda_close', { label, items: humanTranscriptions });
    } else if (label) {
      alert("議事録を作成するための発言がありません。");
    }
  };

  const StatusIndicator = ({ status, label }) => (
    <div className="status-indicator"><span className="status-label">{label}</span><div className={`status-dot ${status ? 'status-connected' : 'status-disconnected'}`}></div></div>
  );

  const StatCard = ({ icon: Icon, label, value, color = "blue" }) => (
    <div className="stat-card"><div className="stat-content"><div className={`stat-icon stat-icon-${color}`}><Icon className="icon" /></div><div className="stat-info"><p className="stat-value">{value}</p><p className="stat-label">{label}</p></div></div></div>
  );

  const RagUpload = () => (
    <div className="control-card">
      <h3 className="card-title"><UploadCloud className="title-icon" />議題ファイル</h3>
      <div className="rag-controls">
        {/* カスタムファイル選択ボタン */}
        <label htmlFor="rag-file-input" className="btn btn-secondary">
          ファイルを選択
        </label>
        <input
          id="rag-file-input" // labelと紐付け
          type="file"
          accept=".txt"
          ref={inputFileRef}
          onChange={(e) => {
            setRagFile(e.target.files[0]);
            setUploadStatus('');
          }}
          className="file-input-hidden" // CSSで非表示にするためのクラス
        />
        <button
          onClick={handleRagFileUpload}
          className="btn btn-primary"
          disabled={!ragFile}
        >
          アップロード
        </button>
      </div>
      {/* 選択中のファイル名とステータス表示 */}
      <div className="upload-status-container">
        {ragFile && <p className="selected-file-name">選択中: {ragFile.name}</p>}
        {uploadStatus && <p className="upload-status">{uploadStatus}</p>}
      </div>
    </div>
  );

  const MinutesUpload = () => (
    <div className="control-card">
      <h3 className="card-title"><UploadCloud className="title-icon" />議事録ファイル</h3>
      <div className="rag-controls">
        <label htmlFor="minutes-file-input" className="btn btn-secondary">
          ファイルを選択
        </label>
        <input
          id="minutes-file-input"
          type="file"
          accept=".txt"
          multiple // 複数ファイル選択を許可
          ref={minutesInputFileRef}
          onChange={(e) => {
            setMinutesFiles(Array.from(e.target.files)); // FileListをArrayに変換
            setMinutesUploadStatus('');
          }}
          className="file-input-hidden"
        />
        <button
          onClick={handleMinutesFileUpload}
          className="btn btn-primary"
          disabled={minutesFiles.length === 0}
        >
          アップロード
        </button>
      </div>
      <div className="upload-status-container">
        {minutesFiles.length > 0 && (
          <p className="selected-file-name">選択中: {minutesFiles.map(f => f.name).join(', ')}</p>
        )}
        {minutesUploadStatus && <p className="upload-status">{minutesUploadStatus}</p>}
      </div>
    </div>
  );

  const ControlTab = () => (
    <div className="tab-content">
      <div className="control-card"><h3 className="card-title"><Mic className="title-icon" />音声認識</h3><div className="main-control"><div className={`recording-indicator ${isStreaming ? 'recording-active' : 'recording-inactive'}`}><div className={`recording-button ${isStreaming ? 'recording' : ''}`}>{isStreaming ? <MicOff className="recording-icon" /> : <Mic className="recording-icon" />}</div><p className="recording-status-text">{isStreaming ? '認識中...' : '停止中'}</p></div><button onClick={toggleStreaming} className={`main-button ${isStreaming ? 'btn-stop' : 'btn-start'}`} disabled={!isConnected || audioDevices.length === 0}>{isStreaming ? '停止' : '開始'}</button></div></div>
      <RagUpload />
      <MinutesUpload />
      <div className="control-card"><h3 className="card-title"><Users className="title-icon" />Zoom会議</h3><div className="zoom-controls"><button onClick={joinZoomMeeting} className="btn btn-success"><Phone className="btn-icon" /><span>参加</span></button><button onClick={leaveZoomMeeting} className="btn btn-danger"><PhoneOff className="btn-icon" /><span>退室</span></button></div></div>
      <div className="stats-grid"><StatCard icon={MessageCircle} label="転写" value={stats.transcripts} color="blue" /><StatCard icon={Volume2} label="音声" value={stats.audio_files} color="green" /><StatCard icon={Activity} label="要約" value={stats.summaries} color="purple" /></div>
    </div>
  );

  const TranscriptionTab = () => (
    <div className="tab-content">
      <div className="tab-header"><h3 className="tab-title">リアルタイム転写</h3><div className="tab-actions"><button className="btn-icon-only" onClick={handleAgendaClose} title="議事録を作成"><FileText /></button><button className="btn-icon-only" onClick={fetchStats} title="統計情報を更新"><RotateCcw /></button></div></div>
      <div className="transcription-list">
        {transcriptions.map((item) => {
          const isBot = item.type === 'bot';
          const isSystem = item.type === 'system';
          let itemClass = 'transcription-item';
          if (isBot) itemClass += ' amy-response';
          if (isSystem) itemClass += ' system-message';
          return (<div key={item.id} className={itemClass}><div className="transcription-header"><span className="timestamp">{item.timestamp}</span>{isBot && <span className="amy-badge">🤖 AI応答</span>}{isSystem && <span className="amy-badge">⚙️ システム</span>}</div><p className="transcription-text">{item.text}</p></div>);
        })}
      </div>
    </div>
  );

  const TimekeeperTab = () => {
    const { remaining, total, label, isActive, isPaused } = timerData;
    const progress = total > 0 ? ((total - remaining) / total) * 100 : 0;
    const formatTime = (s) => { const minutes = Math.floor(s / 60).toString().padStart(2, '0'); const seconds = (s % 60).toString().padStart(2, '0'); return `${minutes}:${seconds}`; };
    let progressColor = 'bg-blue-500';
    if (progress > 80) progressColor = 'bg-yellow-500';
    if (remaining <= 30 && isActive) progressColor = 'bg-red-500 animate-pulse';
    return (
      <div className="tab-content"><div className="control-card"><h3 className="card-title"><Clock className="title-icon" />タイムキーパー</h3>{!isActive ? (<div className="timer-setup"><div className="preset-buttons">{[1, 3, 5, 10].map(min => (<button key={min} className="btn btn-secondary" onClick={() => startTimer(min, `${min}分タイマー`)}>{min}分</button>))}</div><div className="custom-timer"><input type="number" className="custom-input" value={customTimerInput} onChange={(e) => setCustomTimerInput(parseInt(e.target.value, 10))} min="1" /><button className="btn btn-primary" onClick={() => startTimer(customTimerInput, `${customTimerInput}分タイマー`)}>カスタム開始</button></div></div>) : (<div className="timer-display"><p className="timer-label">{label}</p><p className="timer-countdown">{formatTime(remaining)}</p><div className="progress-bar-container"><div className={`progress-bar ${progressColor}`} style={{ width: `${progress}%` }}></div></div><div className="timer-controls"><button className="btn btn-secondary" onClick={isPaused ? resumeTimer : pauseTimer}>{isPaused ? <Play className="btn-icon" /> : <Pause className="btn-icon" />}<span>{isPaused ? '再開' : '一時停止'}</span></button><button className="btn btn-secondary" onClick={extendTimer}><Plus className="btn-icon" /><span>+1分</span></button><button className="btn btn-danger" onClick={stopTimer}><X className="btn-icon" /><span>終了</span></button></div></div>)}</div></div>
    );
  };

  const StatusTab = () => (
    <div className="tab-content">
      <h3 className="tab-title">接続状態</h3>
      <div className="status-list">
        <StatusIndicator status={connectionStatus.server} label="サーバー" />
        <StatusIndicator status={connectionStatus.whisper} label="Whisper API" />
        <StatusIndicator status={connectionStatus.chatgpt} label="ChatGPT API" />
        <StatusIndicator status={connectionStatus.voicevox} label="VOICEVOX" />
      </div>
      <button onClick={() => setShowSettings(!showSettings)} className="btn btn-secondary settings-btn"><Settings className="btn-icon" /><span>詳細設定</span></button>
      {showSettings && (<div className="settings-panel"><h4 className="settings-title">音声設定</h4><div className="setting-item"><label className="setting-label">入力デバイス</label><select className="setting-select" value={selectedDevice} onChange={(e) => setSelectedDevice(e.target.value)}>{audioDevices.map(device => (<option key={device.deviceId} value={device.deviceId}>{device.label || 'Unknown Device'}</option>))}</select></div><button className="btn btn-secondary" onClick={getAudioDevices} style={{width: '100%', marginTop: '10px'}}><RotateCcw className="btn-icon" /><span>デバイス再取得</span></button></div>)}
    </div>
  );

  return (
    <div className={`app ${flash ? 'flash-bg' : ''}`}>
      <header className="header">
        <div className="header-content">
          <div className="header-info">
            <div className="app-icon">AImy</div>
            <div className="app-title">
              <h1>エイミー</h1>
              <p>AI会議アシスタント</p>
            </div>
          </div>
          <div className={`connection-dot ${isConnected ? 'connected' : 'disconnected'}`}></div>
        </div>
      </header>
      <main className="main-content">
        {activeTab === 'control' && <ControlTab />}
        {activeTab === 'transcription' && <TranscriptionTab />}
        {activeTab === 'timer' && <TimekeeperTab />}
        {activeTab === 'status' && <StatusTab />}
      </main>
      <nav className="bottom-nav">
        <div className="nav-container">{
          [{ id: 'control', icon: Mic, label: '制御' }, { id: 'transcription', icon: MessageCircle, label: '転写' }, { id: 'timer', icon: Clock, label: 'タイマー' }, { id: 'status', icon: Activity, label: '状態' }].map((tab) => (
            <button key={tab.id} onClick={() => setActiveTab(tab.id)} className={`nav-button ${activeTab === tab.id ? 'nav-active' : ''}`}>
              <tab.icon className="nav-icon" />
              <span className="nav-label">{tab.label}</span>
            </button>
          ))}
        </div>
      </nav>
      <div className="bottom-spacer"></div>
    </div>
  );
};

export default App;