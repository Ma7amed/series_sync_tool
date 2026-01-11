
import customtkinter as ctk
import threading
from pathlib import Path
from tkinter import filedialog, END
from sync_series import SeriesScanner, SyncProcessor

ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

class SyncApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("Series Sync Tool")
        self.geometry("800x600")

        # Config
        self.ar_dir = ctk.StringVar()
        self.de_dir = ctk.StringVar()
        self.out_dir = ctk.StringVar()
        self.series_name = ctk.StringVar()

        # Layout
        self.grid_columnconfigure(1, weight=1)

        # Row 0: Arabic Dir
        ctk.CTkLabel(self, text="Arabic Video Directory:").grid(row=0, column=0, padx=10, pady=10, sticky="w")
        ctk.CTkEntry(self, textvariable=self.ar_dir).grid(row=0, column=1, padx=10, pady=10, sticky="ew")
        ctk.CTkButton(self, text="Browse", command=self.browse_ar).grid(row=0, column=2, padx=10, pady=10)

        # Row 1: German Dir
        ctk.CTkLabel(self, text="German Audio Directory:").grid(row=1, column=0, padx=10, pady=10, sticky="w")
        ctk.CTkEntry(self, textvariable=self.de_dir).grid(row=1, column=1, padx=10, pady=10, sticky="ew")
        ctk.CTkButton(self, text="Browse", command=self.browse_de).grid(row=1, column=2, padx=10, pady=10)

        # Row 2: Output Dir
        ctk.CTkLabel(self, text="Output Directory:").grid(row=2, column=0, padx=10, pady=10, sticky="w")
        ctk.CTkEntry(self, textvariable=self.out_dir).grid(row=2, column=1, padx=10, pady=10, sticky="ew")
        ctk.CTkButton(self, text="Browse", command=self.browse_out).grid(row=2, column=2, padx=10, pady=10)

        # Row 3: Series Name
        ctk.CTkLabel(self, text="Series Name (Optional):").grid(row=3, column=0, padx=10, pady=10, sticky="w")
        ctk.CTkEntry(self, textvariable=self.series_name).grid(row=3, column=1, padx=10, pady=10, sticky="ew")

        # Row 4: Buttons
        self.btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.btn_frame.grid(row=4, column=0, columnspan=3, pady=10)
        
        self.scan_btn = ctk.CTkButton(self.btn_frame, text="Scan for Matches", command=self.scan_matches)
        self.scan_btn.pack(side="left", padx=10)

        self.sync_btn = ctk.CTkButton(self.btn_frame, text="Start Sync", command=self.start_sync_thread, state="disabled")
        self.sync_btn.pack(side="left", padx=10)

        # Row 5: Header for Table
        self.header_frame = ctk.CTkFrame(self)
        self.header_frame.grid(row=5, column=0, columnspan=3, padx=10, pady=(10,0), sticky="ew")
        
        # Grid config for header/rows:
        # Col 0: Checkbox (Select) - fixed small width
        # Col 1: Tag - fixed width
        # Col 2: Arabic File - weight 1
        # Col 3: German File - weight 1
        # Col 4: Status - weight 1
        
        self.header_frame.grid_columnconfigure(0, minsize=40)
        self.header_frame.grid_columnconfigure(1, minsize=60)
        self.header_frame.grid_columnconfigure(2, weight=1)
        self.header_frame.grid_columnconfigure(3, weight=1)
        self.header_frame.grid_columnconfigure(4, weight=1)

        # "Select All" checkbox in header? Simple text for now
        ctk.CTkLabel(self.header_frame, text="Sel", width=40, font=("Arial", 12, "bold")).grid(row=0, column=0, padx=2, pady=5)
        ctk.CTkLabel(self.header_frame, text="Tag", width=60, anchor="w", font=("Arial", 12, "bold")).grid(row=0, column=1, padx=2, pady=5)
        ctk.CTkLabel(self.header_frame, text="Arabic File", anchor="w", font=("Arial", 12, "bold")).grid(row=0, column=2, padx=2, pady=5, sticky="ew")
        ctk.CTkLabel(self.header_frame, text="German File", anchor="w", font=("Arial", 12, "bold")).grid(row=0, column=3, padx=2, pady=5, sticky="ew")
        ctk.CTkLabel(self.header_frame, text="Status", anchor="w", font=("Arial", 12, "bold")).grid(row=0, column=4, padx=2, pady=5, sticky="ew")

        # Row 6: Matches Scrollable List
        self.scroll_frame = ctk.CTkScrollableFrame(self, height=200)
        self.scroll_frame.grid(row=6, column=0, columnspan=3, padx=10, pady=5, sticky="nsew")
        self.scroll_frame.grid_columnconfigure(0, minsize=40)
        self.scroll_frame.grid_columnconfigure(1, minsize=60)
        self.scroll_frame.grid_columnconfigure(2, weight=1)
        self.scroll_frame.grid_columnconfigure(3, weight=1)
        self.scroll_frame.grid_columnconfigure(4, weight=1)
        
        self.grid_rowconfigure(6, weight=1)

        # Row 7: Log/Status
        self.log_box = ctk.CTkTextbox(self, height=100)
        self.log_box.grid(row=7, column=0, columnspan=3, padx=10, pady=10, sticky="ew")
        
        # State
        self.match_rows = [] 

    def browse_ar(self):
        path = filedialog.askdirectory()
        if path: self.ar_dir.set(path)

    def browse_de(self):
        path = filedialog.askdirectory()
        if path: self.de_dir.set(path)
    
    def browse_out(self):
        path = filedialog.askdirectory()
        if path: self.out_dir.set(path)

    def log(self, msg):
        self.log_box.insert(END, msg + "\n")
        self.log_box.see(END)

    def scan_matches(self):
        ar = Path(self.ar_dir.get())
        de = Path(self.de_dir.get())
        
        if not ar.exists() or not de.exists():
            self.log("Error: Please select valid directories.")
            return

        scanner = SeriesScanner(ar, de)
        matches = scanner.scan()
        
        # Clear previous
        for widget in self.scroll_frame.winfo_children():
            widget.destroy()
        self.match_rows.clear()

        if not matches:
            self.log("No matches found.")
            ctk.CTkLabel(self.scroll_frame, text="No matches found").pack(pady=10)
            self.sync_btn.configure(state="disabled")
        else:
            self.sync_btn.configure(state="normal")
            
            for i, (tag, ar, de) in enumerate(matches):
                # Row Widgets
                # 0: Checkbox
                chk_var = ctk.StringVar(value="on")
                chk = ctk.CTkCheckBox(self.scroll_frame, text="", variable=chk_var, onvalue="on", offvalue="off", width=20)
                chk.grid(row=i, column=0, padx=5, pady=2)
                
                # 1: Tag
                lbl_tag = ctk.CTkLabel(self.scroll_frame, text=tag, width=60, anchor="w")
                lbl_tag.grid(row=i, column=1, padx=5, pady=2, sticky="w")
                
                # 2: Ar
                lbl_ar = ctk.CTkLabel(self.scroll_frame, text=ar.name, anchor="w")
                lbl_ar.grid(row=i, column=2, padx=5, pady=2, sticky="ew")
                
                # 3: De
                lbl_de = ctk.CTkLabel(self.scroll_frame, text=de.name, anchor="w")
                lbl_de.grid(row=i, column=3, padx=5, pady=2, sticky="ew")
                
                # 4: Status
                lbl_status = ctk.CTkLabel(self.scroll_frame, text="Pending", anchor="w", text_color="gray")
                lbl_status.grid(row=i, column=4, padx=5, pady=2, sticky="ew")

                self.match_rows.append({
                    "tag": tag,
                    "ar": ar,
                    "de": de,
                    "status_lbl": lbl_status,
                    "chk_var": chk_var 
                })
            
            self.log(f"Found {len(matches)} matches.")

    def start_sync_thread(self):
        t = threading.Thread(target=self.run_sync)
        t.start()

    def run_sync(self):
        self.scan_btn.configure(state="disabled")
        self.sync_btn.configure(state="disabled")
        
        out_dir = Path(self.out_dir.get())
        out_dir.mkdir(parents=True, exist_ok=True)
        series_name = self.series_name.get()

        processor = SyncProcessor(logger_func=self.log)

        processed_count = 0
        
        for row in self.match_rows:
            # Check if selected
            if row["chk_var"].get() != "on":
                continue

            tag = row["tag"]
            ar = row["ar"]
            de = row["de"]
            lbl = row["status_lbl"]
            
            lbl.configure(text="Processing...", text_color="yellow")
            
            try:
                stem = f"{series_name} {tag}" if series_name else tag
                out = out_dir / f"{stem}.mp4"
                
                result_status = processor.process_pair(tag, ar, de, out)
                
                if result_status.startswith("Done"):
                    color = "green"
                else:
                    color = "red"
                
                lbl.configure(text=result_status, text_color=color)
                processed_count += 1
            except Exception as e:
                lbl.configure(text=f"Error: {str(e)}", text_color="red")
        
        self.log(f"Sync Cycle Done. Processed {processed_count} files.")
        self.scan_btn.configure(state="normal")
        self.sync_btn.configure(state="normal")

if __name__ == "__main__":
    app = SyncApp()
    app.mainloop()
