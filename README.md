# Series Sync Tool (Universal Version)

A powerful video and audio synchronization utility that uses FFmpeg and multiple alignment strategies to perfectly align audio tracks with video files. Whether you're working on a full series in batch mode or a single movie, this tool handles frame rate differences and start-offsets automatically.

![Preview](https://raw.githubusercontent.com/Ma7amed/series_sync_tool/main/preview1.png) *(Placeholder - replace with actual screenshot if available)*

## ✨ Features

- **Universal Sync:** Not limited to any specific language or series. Works for any video/audio pair.
- **Batch Mode:** Automatically scans two directories, matches files by tags (e.g., E01, E02), and processes them all at once.
- **Single File Mode:** Fine-grained control for syncing a specific video and audio file with a custom output name.
- **Flexible Alignment:** Choose between **Video (Blackdetect)**, **Audio (Silencedetect)**, or **None (Manual)** to handle tricky files with copyright text or logos.
- **Speed Correction:** Automatically adjusts audio speed (`atempo`) if input files have different frame rates (e.g., 23.976 vs 25 FPS).
- **On-Demand Cancellation:** Stop any active sync job instantly with the "Cancel" button; partial files are cleaned up automatically.
- **Web Interface:** Modern, dark-themed UI with real-time log streaming and progress tracking.
- **Smart Copy:** Skips re-encoding when possible to preserve quality and save time.

## 🚀 Getting Started

### Prerequisites

- **Python 3.8+**
- **FFmpeg** (Must be in your system PATH)

### Installation

1. **Clone the repository:**
   ```bash
   git clone https://github.com/Ma7amed/series_sync_tool.git
   cd series_sync_tool
   ```

2. **Create a virtual environment:**
   ```bash
   python -m venv .venv
   source .venv/bin/activate  # On Windows: .venv\Scripts\activate
   ```

3. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

## 🛠 Usage

1. **Start the server:**
   ```bash
   python server.py
   ```
2. **Open the UI:**
   Navigate to `http://127.0.0.1:8000` in your web browser.

### Batch Mode
- Select your **Video Source Directory**.
- Select your **Audio Source Directory**.
- Set an **Output Directory** and **Alignment Mode**.
- Click **Scan** to find matches, then click **Start Sync**.

### Single File Mode
- Switch to the **Single File Mode** tab.
- Select your specific video and audio files and **Alignment Mode**.
- Specify the output directory and filename.
- Click **Sync File**.

## 💻 Tech Stack

- **Backend:** FastAPI (Python)
- **Frontend:** Vanilla JavaScript, Tailwind CSS (via CDN), CSS Grid
- **Core Engine:** FFmpeg, subprocess manipulation

## 🤝 Contributing

Contributions are welcome! Please feel free to submit a Pull Request.

## 📜 License

Distributed under the MIT License. See `LICENSE` for more information.
