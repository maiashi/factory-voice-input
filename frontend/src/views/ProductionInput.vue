<template>
  <div class="container">
    <h1>🎙️ 音声生産実績入力システム</h1>

    <!-- 音声入力エリア -->
    <div class="card voice-section">
      <div class="button-group">
        <button 
          @click="toggleRecording" 
          :class="['btn', isRecording ? 'btn-danger' : 'btn-primary']"
        >
          {{ isRecording ? '🛑 録音を停止する' : '🎤 音声入力を始める' }}
        </button>
        <button @click="clearText" class="btn btn-secondary" :disabled="!displayText">
          🗑️ クリア
        </button>
      </div>

      <!-- リアルタイム書き起こし表示 -->
      <div class="text-preview">
        <label>音声認識結果（生テキスト）:</label>
        <textarea 
          v-model="displayText" 
          placeholder="ボタンを押して「加工完了。整備は成形機3番…」のように話してください。"
          rows="4"
        ></textarea>
      </div>
    </div>

    <!-- 送信・ステータスエリア -->
    <div class="card action-section">
      <button 
        @click="sendToBackend" 
        class="btn btn-success btn-large" 
        :disabled="!displayText || isSending"
      >
        {{ isSending ? '🤖 AIが解析して保存中...' : '🚀 データを解析してDBに保存' }}
      </button>

      <!-- 処理結果通知 -->
      <div v-if="statusMessage" :class="['alert', isError ? 'alert-error' : 'alert-success']">
        {{ statusMessage }}
      </div>
    </div>

    <!-- モック表示（現場の確認用イメージ） -->
    <div class="card hint-box">
      <h3>💡 発話のコツ</h3>
      <p>「あ、すいません、○個でした」のように言い直しても、AIが自動で最後の正しい数値を認識して良品・不良品を振り分けます。</p>
    </div>
  </div>
</template>

<script setup>
import { ref, computed } from 'vue'

const voiceText = ref('')
const interimTranscript = ref('')
const isRecording = ref(false)
const isSending = ref(false)
const statusMessage = ref('')
const isError = ref(false)

// 確定済みテキストに途中認識結果（interim）を足してリアルタイム表示する。
// ユーザーがtextareaを編集した場合は確定テキストに反映し、interimを破棄する。
const displayText = computed({
  get: () => voiceText.value + interimTranscript.value,
  set: (value) => {
    voiceText.value = value
    interimTranscript.value = ''
  },
})

// Web Speech API の初期化
let recognition = null
if ('webkitSpeechRecognition' in window || 'SpeechRecognition' in window) {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition
  recognition = new SpeechRecognition()
  recognition.lang = 'ja-JP'       // 日本語に設定
  recognition.interimResults = true // 途中の認識結果も取得
  recognition.continuous = true     // 連続して認識

  recognition.onresult = (event) => {
    let interim = ''
    for (let i = event.resultIndex; i < event.results.length; ++i) {
      const transcript = event.results[i][0].transcript
      if (event.results[i].isFinal) {
        voiceText.value += transcript
      } else {
        interim += transcript
      }
    }
    interimTranscript.value = interim
  }

  recognition.onerror = (event) => {
    console.error('Speech recognition error:', event.error)
    // エラーコードに応じた日本語メッセージ
    const errorMessages = {
      'no-speech': '音声が検出されませんでした。もう一度お試しください。',
      'audio-capture': 'マイクへのアクセスに失敗しました。マイクの権限を確認してください。',
      'not-allowed': '音声認識の許可が拒否されました。ブラウザの設定で許可してください。',
      'network': 'ネットワーク接続に問題があります。接続状態を確認してください。',
      'aborted': '音声認識が取り消されました。'
    }
    statusMessage.value = errorMessages[event.error] || `音声認識エラー: ${event.error}`
    isError.value = true
    isRecording.value = false
  }

  recognition.onend = () => {
    // 音声認識が自動的に停止した際にisRecordingをfalseに設定
    interimTranscript.value = ''
    if (isRecording.value) {
      isRecording.value = false
    }
  }
}

// 録音の開始/停止切り替え
const toggleRecording = () => {
  if (!recognition) {
    alert('お使いのブラウザは音声認識に対応していません。Google Chrome等をお試しください。')
    return
  }

  if (isRecording.value) {
    recognition.stop()
    isRecording.value = false
  } else {
    statusMessage.value = ''
    try {
      recognition.start()
      isRecording.value = true
    } catch (error) {
      console.error('Speech recognition start error:', error)
      statusMessage.value = '音声認識を開始できませんでした。もう一度お試しください。'
      isError.value = true
    }
  }
}

// テキストクリア
const clearText = () => {
  voiceText.value = ''
  interimTranscript.value = ''
  statusMessage.value = ''
}

// バックエンド（FastAPI）へデータを送信
const sendToBackend = async () => {
  isSending.value = true
  statusMessage.value = ''
  isError.value = false

  try {
    // Viteのプロキシ設定を経由して、同ドメインの /api にリクエストを投げる
    const response = await fetch('/api/voice/analyze', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({ text: displayText.value })
    })

    const data = await response.json()

    if (response.ok) {
      statusMessage.value = `✅ ${data.message}`
      voiceText.value = '' // 送信成功後にクリア
      interimTranscript.value = ''
    } else {
      statusMessage.value = `❌ エラー: ${data.detail || '不明なエラー'}`
      isError.value = true
    }
  } catch (error) {
    console.error('API Error:', error)
    statusMessage.value = '❌ バックエンドサーバーとの通信に失敗しました。'
    isError.value = true
  } finally {
    isSending.value = false
  }
}
</script>

<style scoped>
.container {
  max-width: 600px;
  margin: 40px auto;
  padding: 20px;
  font-family: 'Helvetica Neue', Arial, sans-serif;
}

h1 {
  text-align: center;
  color: #333;
  margin-bottom: 30px;
  font-size: 24px;
  white-space: nowrap;
}

.card {
  background: #fff;
  border-radius: 8px;
  padding: 20px;
  margin-bottom: 20px;
  box-shadow: 0 4px 6px rgba(0,0,0,0.1);
}

.button-group {
  display: flex;
  gap: 10px;
  margin-bottom: 15px;
}

.btn {
  padding: 10px 20px;
  border: none;
  border-radius: 4px;
  font-weight: bold;
  cursor: pointer;
  font-size: 16px;
  transition: background 0.2s;
}

.btn-primary { background: #007bff; color: white; }
.btn-primary:hover { background: #0056b3; }
.btn-danger { background: #dc3545; color: white; }
.btn-danger:hover { background: #bd2130; }
.btn-secondary { background: #6c757d; color: white; }
.btn-secondary:hover { background: #5a6268; }
.btn-success { background: #28a745; color: white; }
.btn-success:hover { background: #218838; }

.btn-large {
  width: 100%;
  padding: 15px;
  font-size: 18px;
}

.btn:disabled {
  background: #cccccc !important;
  cursor: not-allowed;
}

.text-preview label {
  display: block;
  margin-bottom: 5px;
  font-weight: bold;
  color: #555;
}

textarea {
  width: 100%;
  padding: 10px;
  box-sizing: border-box;
  border: 1px solid #ccc;
  border-radius: 4px;
  font-size: 16px;
  resize: vertical;
}

.alert {
  margin-top: 15px;
  padding: 15px;
  border-radius: 4px;
  font-weight: bold;
  text-align: center;
}
.alert-success { background: #d4edda; color: #155724; }
.alert-error { background: #f8d7da; color: #721c24; }

.hint-box {
  background: #e2f0d9;
  border-left: 5px solid #70ad47;
}
.hint-box h3 { margin-top: 0; color: #385723; }
.hint-box p { margin-bottom: 0; color: #385723; font-size: 14px; }
</style>

