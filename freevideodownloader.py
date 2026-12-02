"""A small desktop video downloader for content you are authorized to save.

Install the downloader backend with:
    py -m pip install -U yt-dlp imageio-ffmpeg

imageio-ffmpeg provides FFmpeg for merging high-quality video/audio streams and
MP3 conversion. The application does not bypass DRM, paywalls, or access
controls.
"""

from __future__ import annotations

import importlib
import os
import queue
import re
import shutil
import sys
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from tkinter import END, Menu, StringVar, TclError, Tk, filedialog, messagebox, ttk
from urllib.parse import urlsplit


APP_TITLE = "Video Downloader"
GREEN = "#39a900"
DARK_GREEN = "#278000"
TEXT = "#19212b"
MUTED = "#65717d"
BACKGROUND = "#f4f6f8"


@dataclass(frozen=True)
class DownloadJob:
    job_id: str
    url: str
    output_dir: str
    media_type: str
    quality: str


class VideoDownloaderApp:
    def __init__(self, root: Tk) -> None:
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("940x650")
        self.root.minsize(760, 520)
        self.root.configure(bg=BACKGROUND)

        self.url_var = StringVar()
        self.media_type_var = StringVar(value="Video")
        self.quality_var = StringVar(value="1080p")
        self.output_dir_var = StringVar(
            value=str(Path.home() / "Videos")
        )
        self.status_var = StringVar(value="Ready")

        self.jobs: dict[str, str] = {}
        self.job_queue: queue.Queue[DownloadJob] = queue.Queue()
        self.messages: queue.Queue[tuple[str, str, str]] = queue.Queue()
        self._build_menu()
        self._build_ui()

        self.worker = threading.Thread(
            target=self._download_worker,
            name="video-download-worker",
            daemon=True,
        )
        self.worker.start()
        self.root.after(100, self._process_messages)

    def _build_menu(self) -> None:
        menu_bar = Menu(self.root)
        file_menu = Menu(menu_bar, tearoff=False)
        file_menu.add_command(label="Exit", command=self.root.destroy)
        menu_bar.add_cascade(label="File", menu=file_menu)

        help_menu = Menu(menu_bar, tearoff=False)
        help_menu.add_command(label="About", command=self._show_about)
        menu_bar.add_cascade(label="Help", menu=help_menu)
        self.root.config(menu=menu_bar)

    def _build_ui(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TFrame", background=BACKGROUND)
        style.configure("TLabel", background=BACKGROUND, foreground=TEXT)
        style.configure(
            "Title.TLabel", font=("Segoe UI", 19, "bold"), foreground=TEXT
        )
        style.configure(
            "Muted.TLabel", font=("Segoe UI", 9), foreground=MUTED
        )
        style.configure(
            "Accent.TButton",
            background=GREEN,
            foreground="white",
            font=("Segoe UI", 10, "bold"),
            padding=(18, 10),
        )
        style.map(
            "Accent.TButton",
            background=[("active", DARK_GREEN), ("disabled", "#a9c99b")],
        )
        style.configure("TButton", padding=(9, 6), font=("Segoe UI", 9))
        style.configure("TCombobox", padding=5)
        style.configure(
            "Treeview",
            background="white",
            fieldbackground="white",
            foreground=TEXT,
            rowheight=32,
            font=("Segoe UI", 9),
        )
        style.configure(
            "Treeview.Heading",
            background="#e9edf0",
            foreground=TEXT,
            font=("Segoe UI", 9, "bold"),
            padding=8,
        )

        outer = ttk.Frame(self.root, padding=(22, 18))
        outer.pack(fill="both", expand=True)

        heading = ttk.Frame(outer)
        heading.pack(fill="x", pady=(0, 15))
        ttk.Label(heading, text="Video Downloader", style="Title.TLabel").pack(
            side="left"
        )
        ttk.Label(
            heading,
            text="Save videos you own or have permission to download",
            style="Muted.TLabel",
        ).pack(side="right", pady=(8, 0))

        link_section = ttk.LabelFrame(
            outer, text="  Video link  ", padding=(14, 12)
        )
        link_section.pack(fill="x", pady=(0, 12))
        link_row = ttk.Frame(link_section)
        link_row.pack(fill="x")
        self.url_entry = ttk.Entry(
            link_row, textvariable=self.url_var, font=("Segoe UI", 10)
        )
        self.url_entry.pack(side="left", fill="x", expand=True, ipady=7)
        self.url_entry.bind("<Return>", lambda _event: self._add_download())
        ttk.Button(link_row, text="Paste", command=self._paste_link).pack(
            side="left", padx=(8, 0)
        )

        options = ttk.Frame(outer)
        options.pack(fill="x", pady=(0, 12))

        ttk.Label(options, text="Download").pack(side="left", padx=(0, 7))
        self.media_type_combo = ttk.Combobox(
            options,
            textvariable=self.media_type_var,
            values=("Video", "Audio (MP3)"),
            state="readonly",
            width=14,
        )
        self.media_type_combo.pack(side="left", padx=(0, 18))
        self.media_type_combo.bind(
            "<<ComboboxSelected>>", self._on_media_type_changed
        )

        ttk.Label(options, text="Quality").pack(side="left", padx=(0, 7))
        self.quality_combo = ttk.Combobox(
            options,
            textvariable=self.quality_var,
            values=("Best available", "1080p", "720p", "480p", "360p"),
            state="readonly",
            width=16,
        )
        self.quality_combo.pack(side="left", padx=(0, 18))

        ttk.Label(options, text="Save to").pack(side="left", padx=(0, 7))
        folder_entry = ttk.Entry(
            options, textvariable=self.output_dir_var, state="readonly"
        )
        folder_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(
            options, text="Browse...", command=self._choose_output_dir
        ).pack(side="left", padx=(8, 0))

        ttk.Button(
            outer,
            text="  Add to downloads  ",
            style="Accent.TButton",
            command=self._add_download,
        ).pack(anchor="e", pady=(0, 14))

        list_header = ttk.Frame(outer)
        list_header.pack(fill="x", pady=(0, 7))
        ttk.Label(
            list_header, text="Downloads", font=("Segoe UI", 12, "bold")
        ).pack(side="left")
        self.download_count = ttk.Label(
            list_header, text="0 items", style="Muted.TLabel"
        )
        self.download_count.pack(side="right")

        table_frame = ttk.Frame(outer)
        table_frame.pack(fill="both", expand=True)
        columns = ("title", "status", "progress")
        self.download_table = ttk.Treeview(
            table_frame, columns=columns, show="headings", selectmode="browse"
        )
        self.download_table.heading("title", text="Video")
        self.download_table.heading("status", text="Status")
        self.download_table.heading("progress", text="Progress")
        self.download_table.column("title", width=500, minwidth=200)
        self.download_table.column("status", width=130, minwidth=100)
        self.download_table.column("progress", width=180, minwidth=140)
        scrollbar = ttk.Scrollbar(
            table_frame, orient="vertical", command=self.download_table.yview
        )
        self.download_table.configure(yscrollcommand=scrollbar.set)
        self.download_table.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        footer = ttk.Frame(outer)
        footer.pack(fill="x", pady=(12, 0))
        ttk.Label(
            footer,
            textvariable=self.status_var,
            style="Muted.TLabel",
        ).pack(side="left")
        ttk.Label(
            footer,
            text="Video downloads include audio. MP3 conversion is separate.",
            style="Muted.TLabel",
        ).pack(side="right")

    def _on_media_type_changed(self, _event: object = None) -> None:
        if self.media_type_var.get() == "Audio (MP3)":
            self.quality_combo.configure(state="disabled")
        else:
            self.quality_combo.configure(state="readonly")

    def _paste_link(self) -> None:
        try:
            clipboard_text = self.root.clipboard_get()
        except TclError:
            self.status_var.set("Clipboard is empty or unavailable.")
            return
        self.url_var.set(clipboard_text.strip())
        self.url_entry.focus_set()

    def _choose_output_dir(self) -> None:
        selected = filedialog.askdirectory(
            title="Choose download folder",
            initialdir=(
                self.output_dir_var.get()
                if Path(self.output_dir_var.get()).is_dir()
                else str(Path.home())
            ),
            mustexist=True,
        )
        if selected:
            self.output_dir_var.set(selected)

    def _add_download(self) -> None:
        url = self.url_var.get().strip()
        parsed_url = urlsplit(url)
        if (
            parsed_url.scheme not in ("http", "https")
            or not parsed_url.hostname
            or parsed_url.username
            or parsed_url.password
        ):
            messagebox.showwarning(
                "Check the link",
                "Enter a valid http:// or https:// video URL.",
                parent=self.root,
            )
            self.url_entry.focus_set()
            return

        output_dir = self.output_dir_var.get().strip()
        if not output_dir:
            messagebox.showwarning(
                "Choose a folder",
                "Select a folder for the downloaded file.",
                parent=self.root,
            )
            return

        job = DownloadJob(
            job_id=uuid.uuid4().hex,
            url=url,
            output_dir=output_dir,
            media_type=self.media_type_var.get(),
            quality=self.quality_var.get(),
        )
        self.jobs[job.job_id] = "Queued"
        self.download_table.insert(
            "",
            END,
            iid=job.job_id,
            values=(url, "Queued", "Waiting"),
        )
        self.job_queue.put(job)
        self.download_count.configure(text=f"{len(self.jobs)} items")
        self.status_var.set("Download added to queue.")
        self.url_var.set("")
        self.url_entry.focus_set()

    def _download_worker(self) -> None:
        while True:
            job = self.job_queue.get()
            try:
                self._download_one(job)
            finally:
                self.job_queue.task_done()

    def _download_one(self, job: DownloadJob) -> None:
        self.messages.put(("status", job.job_id, "Starting"))
        try:
            yt_dlp = importlib.import_module("yt_dlp")
        except ModuleNotFoundError as error:
            if error.name != "yt_dlp":
                self.messages.put(("error", job.job_id, str(error)))
                return
            self.messages.put(
                (
                    "error",
                    job.job_id,
                    "yt-dlp is not installed for this Python interpreter.\n\n"
                    f"Run this command, then restart the app:\n"
                    f'"{sys.executable}" -m pip install -U yt-dlp',
                )
            )
            return

        try:
            ffmpeg_location = self._find_ffmpeg()
            if job.media_type == "Audio (MP3)" and ffmpeg_location is None:
                self.messages.put(
                    (
                        "error",
                        job.job_id,
                        "MP3 conversion requires FFmpeg. Install it with:\n"
                        f'"{sys.executable}" -m pip install -U imageio-ffmpeg',
                    )
                )
                return
            Path(job.output_dir).mkdir(parents=True, exist_ok=True)
            options = self._build_yt_dlp_options(job, ffmpeg_location)
            options["progress_hooks"] = [
                lambda data: self._report_progress(job.job_id, data)
            ]
            with yt_dlp.YoutubeDL(options) as downloader:
                exit_code = downloader.download([job.url])
            if exit_code:
                raise RuntimeError(
                    "yt-dlp could not complete the download. Check the URL "
                    "and try again."
                )
        except Exception as error:
            message = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", str(error))
            self.messages.put(("error", job.job_id, message))
        else:
            self.messages.put(("complete", job.job_id, "Completed"))

    @staticmethod
    def _find_ffmpeg() -> str | None:
        try:
            imageio_ffmpeg = importlib.import_module("imageio_ffmpeg")
        except ModuleNotFoundError as error:
            if error.name != "imageio_ffmpeg":
                raise
            return shutil.which("ffmpeg")
        return str(imageio_ffmpeg.get_ffmpeg_exe())

    @staticmethod
    def _build_yt_dlp_options(
        job: DownloadJob, ffmpeg_location: str | None
    ) -> dict[str, object]:
        filename = "%(title).160B [%(id)s]"
        if job.media_type == "Audio (MP3)":
            filename += " [%(filesize,filesize_approx)D]"
        else:
            filename += " [%(resolution)s] [%(filesize,filesize_approx)D]"

        options: dict[str, object] = {
            "outtmpl": os.path.join(job.output_dir, filename + ".%(ext)s"),
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "no_color": True,
            "windowsfilenames": os.name == "nt",
        }
        if ffmpeg_location:
            options["ffmpeg_location"] = ffmpeg_location

        if job.media_type == "Audio (MP3)":
            options.update(
                {
                    "format": "bestaudio/best",
                    "postprocessors": [
                        {
                            "key": "FFmpegExtractAudio",
                            "preferredcodec": "mp3",
                            "preferredquality": "192",
                        }
                    ],
                }
            )
            return options

        height = {
            "1080p": 1080,
            "720p": 720,
            "480p": 480,
            "360p": 360,
        }.get(job.quality)
        if ffmpeg_location:
            if height is None:
                options["format"] = "bestvideo+bestaudio/best[acodec!=none]"
            else:
                options["format"] = (
                    f"bestvideo[height<={height}]+bestaudio/"
                    f"best[height<={height}][acodec!=none]"
                )
        else:
            options["format"] = (
                "best[acodec!=none]"
                if height is None
                else f"best[height<={height}][acodec!=none]"
            )
        return options

    def _report_progress(self, job_id: str, data: dict[str, object]) -> None:
        status = data.get("status")
        info = data.get("info_dict") or {}
        title = (
            info.get("title", "Downloading")
            if isinstance(info, dict)
            else "Downloading"
        )
        if status == "downloading":
            downloaded = data.get("downloaded_bytes") or 0
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            progress = (
                f"{downloaded / total:.0%}"
                if isinstance(total, (int, float)) and total > 0
                else "In progress"
            )
            speed = data.get("_speed_str")
            eta = data.get("_eta_str")
            detail = " | ".join(
                part
                for part in (progress, str(speed) if speed else "", f"ETA {eta}" if eta else "")
                if part
            )
            self.messages.put(
                ("progress", job_id, f"{title}\t{detail}")
            )
        elif status == "finished":
            self.messages.put(
                ("progress", job_id, f"{title}\tProcessing...")
            )

    def _process_messages(self) -> None:
        while True:
            try:
                kind, job_id, detail = self.messages.get_nowait()
            except queue.Empty:
                break

            if not self.download_table.exists(job_id):
                continue
            current = list(self.download_table.item(job_id, "values"))
            if kind == "progress":
                title, progress = detail.split("\t", 1)
                self.download_table.item(
                    job_id, values=(title, "Downloading", progress)
                )
                self.jobs[job_id] = "Downloading"
                self.status_var.set(f"Downloading: {title}")
            elif kind == "status":
                current[1] = detail
                self.download_table.item(job_id, values=current)
                self.jobs[job_id] = detail
                self.status_var.set(detail)
            elif kind == "complete":
                current[1] = "Completed"
                current[2] = "100%"
                self.download_table.item(job_id, values=current)
                self.jobs[job_id] = "Completed"
                self.status_var.set("Download completed.")
            elif kind == "error":
                current[1] = "Failed"
                current[2] = "See details"
                self.download_table.item(job_id, values=current)
                self.jobs[job_id] = "Failed"
                self.status_var.set("Download failed.")
                messagebox.showerror(
                    "Download failed",
                    detail or "The downloader returned an unknown error.",
                    parent=self.root,
                )

        self.root.after(100, self._process_messages)

    def _show_about(self) -> None:
        messagebox.showinfo(
            "About Video Downloader",
            "A desktop interface for yt-dlp.\n\n"
            "Only download content you own or are authorized to save. "
            "This app does not bypass DRM or access controls.",
            parent=self.root,
        )


def main() -> None:
    root = Tk()
    VideoDownloaderApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
