import os
import sys
import ssl
import uuid
import json
import shutil
import threading
import subprocess
import urllib.request
import urllib.parse
from tkinter import filedialog, messagebox
import customtkinter as ctk
import minecraft_launcher_lib

# ==========================================
# إعداد وضع التشغيل:
# True  = النسخة المحمولة (Portable)
# False = النسخة العادية (Standard)
# ==========================================
PORTABLE_MODE = True

if PORTABLE_MODE:
    if getattr(sys, "frozen", False):
        BASE_DIR = os.path.dirname(sys.executable)
    else:
        BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    MC_DIR = os.path.join(BASE_DIR, "minecraft_data")
else:
    APPDATA_DIR = os.getenv("APPDATA") or os.path.expanduser("~")
    MC_DIR = os.path.join(APPDATA_DIR, ".BlackFireLauncher")

MODS_DIR = os.path.join(MC_DIR, "mods")
COSMETICS_DIR = os.path.join(MC_DIR, "custom_cosmetics")
ACCOUNTS_FILE = os.path.join(MC_DIR, "accounts.json")
ERROR_LOG = os.path.join(MC_DIR, "launcher_error.log")

for folder in (MC_DIR, MODS_DIR, COSMETICS_DIR):
    os.makedirs(folder, exist_ok=True)

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("dark-blue")


def get_ssl_context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx


def log_error(context_title: str, exc: Exception) -> None:
    import traceback
    try:
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(f"\n=== {context_title} ===\n")
            f.write(traceback.format_exc())
    except OSError:
        pass


def ensure_java_in_path(mc_dir: str) -> str | None:
    existing = shutil.which("java")
    if existing:
        bin_dir = os.path.dirname(existing)
        if bin_dir and bin_dir not in os.environ.get("PATH", ""):
            os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")
        return existing

    search_roots = [
        os.path.join(mc_dir, "runtime"),
        os.environ.get("JAVA_HOME", ""),
        r"C:\Program Files\Java",
        r"C:\Program Files (x86)\Java",
        r"C:\Program Files\Eclipse Adoptium",
        r"C:\Program Files\Microsoft",
    ]
    for root_dir in search_roots:
        if not root_dir or not os.path.isdir(root_dir):
            continue
        for current_root, _, files in os.walk(root_dir):
            if "java.exe" in files:
                java_path = os.path.join(current_root, "java.exe")
                os.environ["PATH"] = current_root + os.pathsep + os.environ.get("PATH", "")
                return java_path
    return None


def offline_uuid(username: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"OfflinePlayer:{username}"))


def get_disk_versions(mc_dir: str) -> list[str]:
    versions_root = os.path.join(mc_dir, "versions")
    if not os.path.isdir(versions_root):
        return []
    result = []
    for entry in os.listdir(versions_root):
        v_dir = os.path.join(versions_root, entry)
        v_json = os.path.join(v_dir, f"{entry}.json")
        if os.path.isdir(v_dir) and os.path.isfile(v_json):
            result.append(entry)
    return sorted(result, reverse=True)


class BlackFireLauncher(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.mode_tag = "Portable" if PORTABLE_MODE else "Standard"
        self.title(f"Black Fire Launcher • {self.mode_tag}")
        self.geometry("920x580")
        self.minsize(840, 520)

        self.bg_sidebar = "#141112"
        self.bg_main = "#1d181a"
        self.bg_card = "#292225"
        self.bg_hover = "#362c30"
        self.accent = "#ef4444" if PORTABLE_MODE else "#f97316"
        self.accent_hover = "#dc2626" if PORTABLE_MODE else "#ea580c"

        self.accounts = self.load_accounts()
        self.active_account = self.accounts[0] if self.accounts else {
            "name": "Tiger_26",
            "type": "Offline",
            "uuid": offline_uuid("Tiger_26"),
            "token": "",
        }
        self.skin_path = ""
        self.cape_path = ""

        self.build_ui()
        self.show_section("play")
        self.refresh_accounts_ui()
        self.refresh_mods_ui()
        threading.Thread(target=self.load_versions_thread, daemon=True).start()

    # ==========================================
    # إدارة الحسابات (أولوية Offline + Ely.by + Microsoft)
    # ==========================================
    def load_accounts(self) -> list[dict]:
        if os.path.isfile(ACCOUNTS_FILE):
            try:
                with open(ACCOUNTS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, list) and data:
                        return data
            except Exception as e:
                log_error("load_accounts", e)
        default_acc = [{
            "name": "Tiger_26",
            "type": "Offline",
            "uuid": offline_uuid("Tiger_26"),
            "token": "",
        }]
        self.save_accounts_data(default_acc)
        return default_acc

    def save_accounts_data(self, acc_list: list[dict]) -> None:
        try:
            with open(ACCOUNTS_FILE, "w", encoding="utf-8") as f:
                json.dump(acc_list, f, ensure_ascii=False, indent=2)
        except Exception as e:
            log_error("save_accounts_data", e)

    def add_account(self):
        name = self.new_acc_name.get().strip()
        acc_type = self.new_acc_type.get()
        if not name:
            messagebox.showwarning("تنبيه", "أدخل اسم اللاعب أولاً.")
            return

        if acc_type == "Offline":
            acc = {
                "name": name,
                "type": "Offline",
                "uuid": offline_uuid(name),
                "token": "",
            }
        elif acc_type == "Ely.by":
            acc = {
                "name": name,
                "type": "Ely.by",
                "uuid": offline_uuid(f"ElyBy:{name}"),
                "token": "",
            }
        else:
            client_id = self.ms_client_id.get().strip()
            if not client_id:
                messagebox.showwarning(
                    "Microsoft OAuth",
                    "أدخل Azure Client ID لتوليد رابط تسجيل دخول Microsoft أو استخدم حساب Offline.",
                )
                return
            try:
                login_url = minecraft_launcher_lib.microsoft_account.get_login_url(client_id, "http://localhost")
                messagebox.showinfo("Microsoft Login", f"افتح هذا الرابط لتسجيل الدخول:\n{login_url}")
                acc = {
                    "name": name,
                    "type": "Microsoft",
                    "uuid": offline_uuid(f"MS:{name}"),
                    "token": "",
                }
            except Exception as e:
                log_error("microsoft_login", e)
                messagebox.showerror("خطأ Microsoft", str(e))
                return

        self.accounts = [a for a in self.accounts if not (a["name"] == acc["name"] and a["type"] == acc["type"])]
        self.accounts.insert(0, acc)
        self.active_account = acc
        self.save_accounts_data(self.accounts)
        self.new_acc_name.delete(0, "end")
        self.refresh_accounts_ui()

    def select_account(self, acc: dict):
        self.active_account = acc
        self.refresh_accounts_ui()

    def delete_account(self, acc: dict):
        if len(self.accounts) <= 1:
            messagebox.showinfo("تنبيه", "يجب الإبقاء على حساب واحد على الأقل.")
            return
        self.accounts = [a for a in self.accounts if a != acc]
        if self.active_account == acc:
            self.active_account = self.accounts[0]
        self.save_accounts_data(self.accounts)
        self.refresh_accounts_ui()

    def refresh_accounts_ui(self):
        acc = self.active_account
        self.active_acc_badge.configure(text=f"{acc['name']}  •  {acc['type']}")

        if hasattr(self, "accounts_list_frame"):
            for w in self.accounts_list_frame.winfo_children():
                w.destroy()
            for a in self.accounts:
                is_cur = (a == self.active_account)
                row = ctk.CTkFrame(
                    self.accounts_list_frame,
                    fg_color=self.bg_hover if is_cur else self.bg_card,
                    corner_radius=8,
                )
                row.pack(fill="x", padx=6, pady=4)

                tag_color = "#f97316" if a["type"] == "Offline" else ("#38bdf8" if a["type"] == "Microsoft" else "#facc15")
                ctk.CTkLabel(
                    row,
                    text=f"{a['name']}   [{a['type']}]",
                    font=ctk.CTkFont(size=13, weight="bold"),
                    text_color=tag_color if is_cur else "#e5e7eb",
                ).pack(side="left", padx=12, pady=8)

                ctk.CTkButton(
                    row,
                    text="حذف",
                    width=55,
                    height=26,
                    fg_color="#dc2626",
                    hover_color="#991b1b",
                    command=lambda item=a: self.delete_account(item),
                ).pack(side="right", padx=8)

                ctk.CTkButton(
                    row,
                    text="مفعّل" if is_cur else "اختيار",
                    width=70,
                    height=26,
                    fg_color=self.accent if is_cur else "#3f383b",
                    hover_color=self.accent_hover,
                    command=lambda item=a: self.select_account(item),
                ).pack(side="right", padx=4)

    # ==========================================
    # بناء الواجهة الرئيسية
    # ==========================================
    def build_ui(self):
        self.sidebar = ctk.CTkFrame(self, width=215, corner_radius=0, fg_color=self.bg_sidebar)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        brand = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        brand.pack(fill="x", padx=14, pady=(18, 12))
        ctk.CTkLabel(
            brand, text="BLACK FIRE LAUNCHER", font=ctk.CTkFont(size=14, weight="bold"), text_color="#ffffff"
        ).pack(anchor="w")
        ctk.CTkLabel(
            brand, text=f"{self.mode_tag} • Offline Priority", font=ctk.CTkFont(size=11), text_color=self.accent
        ).pack(anchor="w")

        acc_box = ctk.CTkFrame(self.sidebar, fg_color=self.bg_card, corner_radius=8)
        acc_box.pack(fill="x", padx=12, pady=(0, 14))
        ctk.CTkLabel(acc_box, text="الحساب الحالي", font=ctk.CTkFont(size=10), text_color="#a1a1aa").pack(
            anchor="w", padx=10, pady=(6, 0)
        )
        self.active_acc_badge = ctk.CTkLabel(
            acc_box, text="", font=ctk.CTkFont(size=12, weight="bold"), text_color="#ffffff"
        )
        self.active_acc_badge.pack(anchor="w", padx=10, pady=(0, 8))

        self.nav_btns = {}
        nav_items = [
            ("play", "🔥  الرئيسية والتشغيل"),
            ("mods", "🧩  المودات والترتيب"),
            ("download_mods", "⬇  تحميل مودات (Modrinth)"),
            ("accounts", "👤  تعدد الحسابات"),
            ("skins", "👕  السكين والعباءة"),
        ]
        for key, title in nav_items:
            btn = ctk.CTkButton(
                self.sidebar,
                text=title,
                anchor="w",
                height=38,
                corner_radius=8,
                fg_color="transparent",
                hover_color=self.bg_hover,
                font=ctk.CTkFont(size=12, weight="bold"),
                command=lambda k=key: self.show_section(k),
            )
            btn.pack(fill="x", padx=12, pady=3)
            self.nav_btns[key] = btn

        ctk.CTkButton(
            self.sidebar,
            text="📂 فتح مجلد البيانات",
            height=34,
            corner_radius=8,
            fg_color=self.bg_card,
            hover_color=self.bg_hover,
            command=lambda: os.startfile(MC_DIR),
        ).pack(side="bottom", fill="x", padx=12, pady=14)

        self.main_wrap = ctk.CTkFrame(self, corner_radius=0, fg_color=self.bg_main)
        self.main_wrap.pack(side="right", fill="both", expand=True)

        self.status_bar = ctk.CTkFrame(self.main_wrap, height=42, corner_radius=0, fg_color=self.bg_sidebar)
        self.status_bar.pack(side="bottom", fill="x")
        self.status_bar.pack_propagate(False)

        self.status_lbl = ctk.CTkLabel(
            self.status_bar, text="جاهز • الوضع المحلي مفعّل", font=ctk.CTkFont(size=12), text_color="#e4e4e7"
        )
        self.status_lbl.pack(side="left", padx=14)

        self.progress_bar = ctk.CTkProgressBar(
            self.status_bar, width=210, height=10, progress_color=self.accent
        )
        self.progress_bar.set(0)
        self.progress_bar.pack(side="right", padx=14)

        self.pages_area = ctk.CTkFrame(self.main_wrap, fg_color="transparent")
        self.pages_area.pack(fill="both", expand=True, padx=18, pady=16)

        self.pages = {}
        self.build_play_page()
        self.build_mods_page()
        self.build_download_mods_page()
        self.build_accounts_page()
        self.build_skins_page()

    def show_section(self, key: str):
        for k, btn in self.nav_btns.items():
            btn.configure(fg_color=self.bg_card if k == key else "transparent")
        for k, page in self.pages.items():
            if k == key:
                page.pack(fill="both", expand=True)
            else:
                page.pack_forget()
        if key == "mods":
            self.refresh_mods_ui()

    # ==========================================
    # صفحة التشغيل والإصدارات وFabric/Forge
    # ==========================================
    def build_play_page(self):
        page = ctk.CTkFrame(self.pages_area, fg_color="transparent")
        self.pages["play"] = page

        top_banner = ctk.CTkFrame(page, fg_color=self.bg_card, corner_radius=12)
        top_banner.pack(fill="x", pady=(0, 14))
        ctk.CTkLabel(
            top_banner,
            text="Black Fire Launcher — إدارة النسخ والتشغيل",
            font=ctk.CTkFont(size=17, weight="bold"),
        ).pack(anchor="w", padx=16, pady=(12, 2))
        ctk.CTkLabel(
            top_banner,
            text="تثبيت آمن للنسخة الأساسية وFabric مع التحقق من الجافا لتفادي أخطاء التشغيل",
            font=ctk.CTkFont(size=12),
            text_color="#a1a1aa",
        ).pack(anchor="w", padx=16, pady=(0, 12))

        grid_row = ctk.CTkFrame(page, fg_color="transparent")
        grid_row.pack(fill="both", expand=True, pady=(0, 14))

        left_card = ctk.CTkFrame(grid_row, fg_color=self.bg_card, corner_radius=12)
        left_card.pack(side="left", fill="both", expand=True, padx=(0, 8))

        ctk.CTkLabel(left_card, text="الإصدار والمحمّل (Version & Loader)", font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=14, pady=(14, 6)
        )

        self.version_combo = ctk.CTkComboBox(
            left_card, height=36, state="readonly", values=["جاري الجلب..."]
        )
        self.version_combo.pack(fill="x", padx=14, pady=(0, 12))

        btns_row = ctk.CTkFrame(left_card, fg_color="transparent")
        btns_row.pack(fill="x", padx=14, pady=(0, 10))

        self.fabric_btn = ctk.CTkButton(
            btns_row,
            text="تثبيت Fabric (آمن)",
            height=36,
            fg_color="#b91c1c",
            hover_color="#991b1b",
            font=ctk.CTkFont(weight="bold"),
            state="disabled",
            command=lambda: self.start_loader_thread("fabric"),
        )
        self.fabric_btn.pack(side="left", fill="x", expand=True, padx=(0, 5))

        self.forge_btn = ctk.CTkButton(
            btns_row,
            text="تثبيت Forge",
            height=36,
            fg_color="#c2410c",
            hover_color="#9a3412",
            font=ctk.CTkFont(weight="bold"),
            state="disabled",
            command=lambda: self.start_loader_thread("forge"),
        )
        self.forge_btn.pack(side="right", fill="x", expand=True, padx=(5, 0))

        ctk.CTkLabel(
            left_card,
            text="• يثبّت اللانشر النسخة الأساسية وبيئة Java أولاً ثم يثبّت Fabric ويختاره تلقائياً.",
            font=ctk.CTkFont(size=11),
            text_color="#a1a1aa",
            wraplength=340,
            justify="right",
        ).pack(anchor="w", padx=14, pady=(4, 12))

        right_card = ctk.CTkFrame(grid_row, width=250, fg_color=self.bg_card, corner_radius=12)
        right_card.pack(side="right", fill="y", padx=(8, 0))
        right_card.pack_propagate(False)

        ctk.CTkLabel(right_card, text="الذاكرة (RAM MB)", font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=14, pady=(14, 6)
        )
        self.ram_entry = ctk.CTkEntry(right_card, height=35, justify="center")
        self.ram_entry.insert(0, "2048")
        self.ram_entry.pack(fill="x", padx=14, pady=(0, 12))

        self.fullscreen_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            right_card, text="تشغيل بملء الشاشة", variable=self.fullscreen_var, fg_color=self.accent
        ).pack(anchor="w", padx=14, pady=(4, 12))

        self.launch_btn = ctk.CTkButton(
            page,
            text="🔥   تشغيل Black Fire Launcher",
            height=50,
            corner_radius=10,
            fg_color=self.accent,
            hover_color=self.accent_hover,
            font=ctk.CTkFont(size=16, weight="bold"),
            state="disabled",
            command=self.start_launch_thread,
        )
        self.launch_btn.pack(fill="x")

    # ==========================================
    # صفحة إدارة وترتيب المودات
    # ==========================================
    def build_mods_page(self):
        page = ctk.CTkFrame(self.pages_area, fg_color="transparent")
        self.pages["mods"] = page

        hdr = ctk.CTkFrame(page, fg_color="transparent")
        hdr.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(hdr, text="إدارة وترتيب المودات (Mods)", font=ctk.CTkFont(size=17, weight="bold")).pack(side="left")

        ctk.CTkButton(
            hdr, text="📂 مجلد Mods", width=105, height=32, fg_color=self.bg_card, command=lambda: os.startfile(MODS_DIR)
        ).pack(side="right", padx=(6, 0))
        ctk.CTkButton(
            hdr, text="+ إضافة مودات", width=115, height=32, fg_color=self.accent, hover_color=self.accent_hover, command=self.add_local_mods
        ).pack(side="right")

        self.mods_scroll = ctk.CTkScrollableFrame(page, fg_color=self.bg_card, corner_radius=10)
        self.mods_scroll.pack(fill="both", expand=True)

    def refresh_mods_ui(self):
        for w in self.mods_scroll.winfo_children():
            w.destroy()
        files = sorted([
            f for f in os.listdir(MODS_DIR)
            if f.lower().endswith(".jar") or f.lower().endswith(".jar.disabled")
        ])
        if not files:
            ctk.CTkLabel(self.mods_scroll, text="لا توجد مودات حالياً. أضف ملفات .jar أو حمّلها من Modrinth.", text_color="#a1a1aa").pack(pady=40)
            return

        for idx, fn in enumerate(files):
            enabled = fn.endswith(".jar")
            display_name = fn[:-9] if fn.endswith(".disabled") else fn
            row = ctk.CTkFrame(self.mods_scroll, fg_color=self.bg_main, corner_radius=8)
            row.pack(fill="x", padx=6, pady=4)

            var = ctk.BooleanVar(value=enabled)
            ctk.CTkCheckBox(
                row,
                text=f"{idx + 1}. {display_name}",
                variable=var,
                fg_color=self.accent,
                text_color="#ffffff" if enabled else "#71717a",
                command=lambda name=fn: self.toggle_mod_file(name),
            ).pack(side="left", padx=10, pady=8)

            ctk.CTkButton(
                row, text="🗑", width=32, height=28, fg_color="#dc2626", hover_color="#991b1b",
                command=lambda name=fn: self.delete_mod_file(name)
            ).pack(side="right", padx=6)

            if idx < len(files) - 1:
                ctk.CTkButton(
                    row, text="↓", width=30, height=28, fg_color=self.bg_card,
                    command=lambda i=idx, lst=files: self.swap_mods_order(lst, i, i + 1)
                ).pack(side="right", padx=2)
            if idx > 0:
                ctk.CTkButton(
                    row, text="↑", width=30, height=28, fg_color=self.bg_card,
                    command=lambda i=idx, lst=files: self.swap_mods_order(lst, i, i - 1)
                ).pack(side="right", padx=2)

    def swap_mods_order(self, files: list[str], i: int, j: int):
        p1 = os.path.join(MODS_DIR, files[i])
        p2 = os.path.join(MODS_DIR, files[j])
        tmp = os.path.join(MODS_DIR, "__swap_tmp__.jar")
        if os.path.exists(p1) and os.path.exists(p2):
            os.replace(p1, tmp)
            os.replace(p2, p1)
            os.replace(tmp, p2)
        self.refresh_mods_ui()

    def toggle_mod_file(self, fn: str):
        p = os.path.join(MODS_DIR, fn)
        if os.path.exists(p):
            os.rename(p, p + ".disabled" if fn.endswith(".jar") else p[:-9])
        self.refresh_mods_ui()

    def delete_mod_file(self, fn: str):
        p = os.path.join(MODS_DIR, fn)
        if os.path.exists(p):
            os.remove(p)
        self.refresh_mods_ui()

    def add_local_mods(self):
        chosen = filedialog.askopenfilenames(filetypes=[("Minecraft Mod JAR", "*.jar")])
        for src in chosen:
            shutil.copy2(src, os.path.join(MODS_DIR, os.path.basename(src)))
        self.refresh_mods_ui()

    # ==========================================
    # تحميل المودات مباشرة من Modrinth API (مع إصلاح SSL)
    # ==========================================
    def build_download_mods_page(self):
        page = ctk.CTkFrame(self.pages_area, fg_color="transparent")
        self.pages["download_mods"] = page

        ctk.CTkLabel(page, text="تحميل المودات من Modrinth", font=ctk.CTkFont(size=17, weight="bold")).pack(anchor="w", pady=(0, 8))

        search_row = ctk.CTkFrame(page, fg_color="transparent")
        search_row.pack(fill="x", pady=(0, 10))

        self.mod_search_entry = ctk.CTkEntry(search_row, height=36, placeholder_text="ابحث عن مود (مثل Sodium, Fabric API, Lithium)...")
        self.mod_search_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))

        ctk.CTkButton(
            search_row, text="بحث", width=95, height=36, fg_color=self.accent, hover_color=self.accent_hover,
            command=lambda: threading.Thread(target=self.search_modrinth_thread, daemon=True).start()
        ).pack(side="right")

        self.modrinth_results = ctk.CTkScrollableFrame(page, fg_color=self.bg_card, corner_radius=10)
        self.modrinth_results.pack(fill="both", expand=True)

    def search_modrinth_thread(self):
        query = self.mod_search_entry.get().strip() or "sodium"
        url = f"https://api.modrinth.com/v2/search?query={urllib.parse.quote(query)}&limit=12"
        req = urllib.request.Request(url, headers={"User-Agent": "BlackFireLauncher/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=12, context=get_ssl_context()) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                hits = data.get("hits", [])
            self.after(0, self.render_modrinth_hits, hits)
        except Exception as e:
            log_error("search_modrinth", e)
            self.after(0, lambda: messagebox.showerror("خطأ Modrinth", f"تعذر البحث:\n{e}"))

    def render_modrinth_hits(self, hits: list[dict]):
        for w in self.modrinth_results.winfo_children():
            w.destroy()
        if not hits:
            ctk.CTkLabel(self.modrinth_results, text="لم يتم العثور على نتائج.").pack(pady=25)
            return
        for item in hits:
            project_id = item.get("project_id")
            title = item.get("title", "Mod")
            desc = item.get("description", "")
            row = ctk.CTkFrame(self.modrinth_results, fg_color=self.bg_main, corner_radius=8)
            row.pack(fill="x", padx=6, pady=4)

            info = ctk.CTkFrame(row, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True, padx=10, pady=8)
            ctk.CTkLabel(info, text=title, font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w")
            ctk.CTkLabel(info, text=desc[:95], font=ctk.CTkFont(size=11), text_color="#a1a1aa").pack(anchor="w")

            ctk.CTkButton(
                row, text="تحميل", width=80, height=32, fg_color=self.accent, hover_color=self.accent_hover,
                command=lambda pid=project_id, mtitle=title: threading.Thread(
                    target=self.download_modrinth_latest, args=(pid, mtitle), daemon=True
                ).start()
            ).pack(side="right", padx=10)

    def download_modrinth_latest(self, project_id: str, title: str):
        url = f"https://api.modrinth.com/v2/project/{project_id}/version"
        req = urllib.request.Request(url, headers={"User-Agent": "BlackFireLauncher/1.0"})
        ctx = get_ssl_context()
        self.after(0, lambda: self.status_lbl.configure(text=f"جاري تحميل {title}..."))
        try:
            with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
                versions = json.loads(resp.read().decode("utf-8"))
            if not versions:
                raise Exception("لا توجد ملفات متاحة لهذا المود.")

            selected_ver = next(
                (v for v in versions if "fabric" in [l.lower() for l in v.get("loaders", [])]),
                versions[0]
            )
            files = selected_ver.get("files", [])
            jar_file = next((f for f in files if f.get("filename", "").endswith(".jar")), None)
            if not jar_file:
                raise Exception("لم يتم العثور على ملف .jar.")

            dl_url = jar_file["url"]
            out_path = os.path.join(MODS_DIR, jar_file["filename"])
            dl_req = urllib.request.Request(dl_url, headers={"User-Agent": "BlackFireLauncher/1.0"})

            with urllib.request.urlopen(dl_req, timeout=30, context=ctx) as dl_resp, open(out_path, "wb") as out_f:
                shutil.copyfileobj(dl_resp, out_f)

            self.after(0, lambda: self.status_lbl.configure(text=f"تم تحميل {title} بنجاح!"))
            self.after(0, lambda: messagebox.showinfo("تم التحميل", f"تم تحميل {title} بنجاح إلى مجلد mods!"))
        except Exception as e:
            log_error("download_modrinth", e)
            self.after(0, lambda: self.status_lbl.configure(text="فشل تحميل المود"))
            self.after(0, lambda: messagebox.showerror("فشل التحميل", str(e)))

    # ==========================================
    # صفحة تعدد الحسابات
    # ==========================================
    def build_accounts_page(self):
        page = ctk.CTkFrame(self.pages_area, fg_color="transparent")
        self.pages["accounts"] = page

        ctk.CTkLabel(page, text="تعدد الحسابات (Offline أولوية)", font=ctk.CTkFont(size=17, weight="bold")).pack(anchor="w", pady=(0, 10))

        add_card = ctk.CTkFrame(page, fg_color=self.bg_card, corner_radius=10)
        add_card.pack(fill="x", pady=(0, 12))

        form_row = ctk.CTkFrame(add_card, fg_color="transparent")
        form_row.pack(fill="x", padx=12, pady=12)

        self.new_acc_name = ctk.CTkEntry(form_row, height=34, placeholder_text="اسم الحساب...")
        self.new_acc_name.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.new_acc_type = ctk.CTkComboBox(form_row, width=130, height=34, state="readonly", values=["Offline", "Ely.by", "Microsoft"])
        self.new_acc_type.set("Offline")
        self.new_acc_type.pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            form_row, text="+ إضافة", width=85, height=34, fg_color=self.accent, hover_color=self.accent_hover,
            command=self.add_account
        ).pack(side="right")

        self.ms_client_id = ctk.CTkEntry(add_card, height=32, placeholder_text="Azure Client ID (مطلوب فقط عند اختيار Microsoft)")
        self.ms_client_id.pack(fill="x", padx=12, pady=(0, 12))

        self.accounts_list_frame = ctk.CTkScrollableFrame(page, fg_color=self.bg_card, corner_radius=10)
        self.accounts_list_frame.pack(fill="both", expand=True)

    # ==========================================
    # صفحة السكين والعباءة
    # ==========================================
    def build_skins_page(self):
        page = ctk.CTkFrame(self.pages_area, fg_color="transparent")
        self.pages["skins"] = page

        ctk.CTkLabel(page, text="السكين والعباءة (Skin & Cape)", font=ctk.CTkFont(size=17, weight="bold")).pack(anchor="w", pady=(0, 12))
        card = ctk.CTkFrame(page, fg_color=self.bg_card, corner_radius=10)
        card.pack(fill="x", pady=(0, 12))

        self.skin_lbl = ctk.CTkLabel(card, text="السكين: غير محدد", text_color="#a1a1aa")
        self.skin_lbl.pack(anchor="w", padx=14, pady=(14, 4))
        ctk.CTkButton(card, text="اختيار ملف سكين (PNG)", fg_color=self.accent, hover_color=self.accent_hover, command=self.pick_skin).pack(fill="x", padx=14, pady=(0, 12))

        self.cape_lbl = ctk.CTkLabel(card, text="العباءة: غير محددة", text_color="#a1a1aa")
        self.cape_lbl.pack(anchor="w", padx=14, pady=(4, 4))
        ctk.CTkButton(card, text="اختيار ملف عباءة (PNG)", fg_color=self.accent, hover_color=self.accent_hover, command=self.pick_cape).pack(fill="x", padx=14, pady=(0, 14))

    def pick_skin(self):
        p = filedialog.askopenfilename(filetypes=[("PNG", "*.png")])
        if p:
            self.skin_path = p
            self.skin_lbl.configure(text=f"السكين: {os.path.basename(p)}", text_color=self.accent)

    def pick_cape(self):
        p = filedialog.askopenfilename(filetypes=[("PNG", "*.png")])
        if p:
            self.cape_path = p
            self.cape_lbl.configure(text=f"العباءة: {os.path.basename(p)}", text_color=self.accent)

    # ==========================================
    # الإصدارات وتثبيت Fabric/Forge والتشغيل الآمن
    # ==========================================
    def load_versions_thread(self):
        try:
            disk_vers = get_disk_versions(MC_DIR)
            remote = minecraft_launcher_lib.utils.get_version_list()
            releases = [v["id"] for v in remote if v.get("type") == "release"]
            merged = list(dict.fromkeys(disk_vers + releases))
            self.after(0, self.on_versions_loaded, merged)
        except Exception as e:
            log_error("load_versions", e)
            disk_vers = get_disk_versions(MC_DIR)
            self.after(0, self.on_versions_loaded, disk_vers)

    def on_versions_loaded(self, versions: list[str]):
        if versions:
            self.version_combo.configure(values=versions)
            self.version_combo.set(versions[0])
            self.launch_btn.configure(state="normal")
            self.fabric_btn.configure(state="normal")
            self.forge_btn.configure(state="normal")
            self.status_lbl.configure(text="جاهز للتشغيل (Offline)")
        else:
            self.status_lbl.configure(text="تعذر جلب الإصدارات - تحقق من الإنترنت")

    def make_callback(self):
        max_val = 1

        def set_max(v):
            nonlocal max_val
            max_val = max(int(v), 1)

        def set_prog(v):
            self.after(0, lambda: self.progress_bar.set(min(max(float(v) / max_val, 0.0), 1.0)))

        def set_stat(txt):
            self.after(0, lambda: self.status_lbl.configure(text=str(txt)))

        return {"setMax": set_max, "setProgress": set_prog, "setStatus": set_stat}

    def start_loader_thread(self, loader: str):
        selected = self.version_combo.get().strip()
        base_ver = selected.split("-")[-1] if ("fabric" in selected.lower() or "forge" in selected.lower()) else selected
        if not base_ver:
            return
        self.launch_btn.configure(state="disabled")
        self.fabric_btn.configure(state="disabled")
        self.forge_btn.configure(state="disabled")
        threading.Thread(target=self.install_loader_worker, args=(loader, base_ver), daemon=True).start()

    def install_loader_worker(self, loader: str, base_ver: str):
        cb = self.make_callback()
        try:
            cb["setStatus"](f"جاري تجهيز النسخة الأساسية {base_ver}...")
            minecraft_launcher_lib.install.install_minecraft_version(base_ver, MC_DIR, callback=cb)

            java_found = ensure_java_in_path(MC_DIR)
            if not java_found:
                raise FileNotFoundError(
                    "لم يتم العثور على java.exe في مجلد اللانشر أو النظام. ثبّت Java 21 وأضفها إلى PATH."
                )

            if loader == "fabric":
                cb["setStatus"](f"جاري تثبيت Fabric على {base_ver}...")
                minecraft_launcher_lib.fabric.install_fabric(base_ver, MC_DIR, callback=cb)
            elif loader == "forge":
                cb["setStatus"](f"جاري البحث عن Forge للإصدار {base_ver}...")
                forge_ver = minecraft_launcher_lib.forge.find_forge_version(base_ver)
                if not forge_ver:
                    raise RuntimeError(f"لا يتوفر Forge للإصدار {base_ver}")
                minecraft_launcher_lib.forge.install_forge_version(forge_ver, MC_DIR, callback=cb)

            disk_vers = get_disk_versions(MC_DIR)
            remote = minecraft_launcher_lib.utils.get_version_list()
            releases = [v["id"] for v in remote if v.get("type") == "release"]
            merged = list(dict.fromkeys(disk_vers + releases))

            matched = next((v for v in disk_vers if loader in v.lower() and base_ver in v), None)

            def done():
                self.version_combo.configure(values=merged)
                if matched:
                    self.version_combo.set(matched)
                cb["setStatus"](f"تم تثبيت {loader.upper()} بنجاح ({matched or base_ver})")
                messagebox.showinfo("تم التثبيت", f"تم تثبيت {loader.upper()} بنجاح!")

            self.after(0, done)
        except Exception as e:
            log_error(f"install_{loader}", e)
            self.after(0, lambda: messagebox.showerror("خطأ التثبيت", f"{e}\n\nراجع ملف launcher_error.log للتفاصيل."))
        finally:
            self.after(0, lambda: self.launch_btn.configure(state="normal"))
            self.after(0, lambda: self.fabric_btn.configure(state="normal"))
            self.after(0, lambda: self.forge_btn.configure(state="normal"))

    def start_launch_thread(self):
        version = self.version_combo.get().strip()
        ram_str = self.ram_entry.get().strip()
        if not version or not ram_str.isdigit():
            messagebox.showwarning("تنبيه", "تحقق من اختيار الإصدار وإدخال الرام بشكل صحيح.")
            return
        self.launch_btn.configure(state="disabled")
        threading.Thread(target=self.launch_worker, args=(version, int(ram_str)), daemon=True).start()

    def launch_worker(self, version: str, ram_mb: int):
        cb = self.make_callback()
        acc = self.active_account
        username = acc["name"]
        try:
            player_cos = os.path.join(COSMETICS_DIR, username)
            os.makedirs(player_cos, exist_ok=True)
            if self.skin_path and os.path.isfile(self.skin_path):
                shutil.copy2(self.skin_path, os.path.join(player_cos, "skin.png"))
            if self.cape_path and os.path.isfile(self.cape_path):
                shutil.copy2(self.cape_path, os.path.join(player_cos, "cape.png"))

            if "fabric-" in version.lower():
                parts = version.split("-")
                mc_base = parts[-1]
                if mc_base and mc_base not in get_disk_versions(MC_DIR):
                    cb["setStatus"](f"تثبيت النسخة الأساسية {mc_base} لـ Fabric...")
                    minecraft_launcher_lib.install.install_minecraft_version(mc_base, MC_DIR, callback=cb)

            cb["setStatus"](f"التحقق من ملفات الإصدار {version}...")
            minecraft_launcher_lib.install.install_minecraft_version(version, MC_DIR, callback=cb)

            ensure_java_in_path(MC_DIR)

            jvm_args = [f"-Xmx{ram_mb}M", f"-Xms{max(512, ram_mb // 2)}M"]
            options = {
                "username": username,
                "uuid": acc.get("uuid") or offline_uuid(username),
                "token": acc.get("token") or "",
                "jvmArguments": jvm_args,
            }
            if self.fullscreen_var.get():
                options["customResolution"] = {"width": "1280", "height": "720"}

            cb["setStatus"]("توليد أمر التشغيل والتحقق من Java...")
            cmd = minecraft_launcher_lib.command.get_minecraft_command(version, MC_DIR, options)

            java_bin = cmd[0]
            if not os.path.isfile(java_bin):
                fallback_java = shutil.which("javaw") or shutil.which("java") or ensure_java_in_path(MC_DIR)
                if fallback_java:
                    cmd[0] = fallback_java
                else:
                    raise FileNotFoundError(f"ملف الجافا غير موجود: {java_bin}")

            subprocess.Popen(cmd, cwd=MC_DIR)
            cb["setStatus"](f"تم تشغيل {version} بحساب {username} ({acc['type']})")
        except Exception as e:
            log_error("launch_worker", e)
            self.after(0, lambda: messagebox.showerror("فشل التشغيل", f"{e}\n\nتم حفظ التفاصيل في launcher_error.log"))
            cb["setStatus"]("فشل التشغيل")
        finally:
            self.after(0, lambda: self.launch_btn.configure(state="normal"))


if __name__ == "__main__":
    app = BlackFireLauncher()
    app.mainloop()