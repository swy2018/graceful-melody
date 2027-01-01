#include "ms4_embed_host.h"

#include <algorithm>
#include <fstream>
#include <vector>

Ms4EmbedHost* Ms4EmbedHost::active_instance_ = nullptr;

namespace {

constexpr wchar_t kClipHostClassName[] = L"YUNLU_MS4_CLIP_HOST";
bool g_clip_class_registered = false;

std::wstring Utf8ToWide(const std::string& utf8) {
  if (utf8.empty()) return L"";
  int needed = MultiByteToWideChar(CP_UTF8, 0, utf8.data(),
                                   static_cast<int>(utf8.size()), nullptr, 0);
  if (needed <= 0) return L"";
  std::wstring out(static_cast<size_t>(needed), L'\0');
  MultiByteToWideChar(CP_UTF8, 0, utf8.data(), static_cast<int>(utf8.size()),
                      out.data(), needed);
  return out;
}

int GetIntArg(const flutter::EncodableMap& map, const char* key, int fallback) {
  auto it = map.find(flutter::EncodableValue(key));
  if (it == map.end()) return fallback;
  if (auto* v = std::get_if<int32_t>(&it->second)) return *v;
  if (auto* v = std::get_if<int64_t>(&it->second)) return static_cast<int>(*v);
  if (auto* v = std::get_if<double>(&it->second)) return static_cast<int>(*v);
  return fallback;
}

bool GetBoolArg(const flutter::EncodableMap& map, const char* key,
                bool fallback) {
  auto it = map.find(flutter::EncodableValue(key));
  if (it == map.end()) return fallback;
  if (auto* v = std::get_if<bool>(&it->second)) return *v;
  return fallback;
}

std::string GetStringArg(const flutter::EncodableMap& map, const char* key) {
  auto it = map.find(flutter::EncodableValue(key));
  if (it == map.end()) return "";
  if (auto* v = std::get_if<std::string>(&it->second)) return *v;
  return "";
}

LRESULT CALLBACK ClipHostWndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
  if (msg == WM_ERASEBKGND) {
    HDC hdc = reinterpret_cast<HDC>(wp);
    RECT rc{};
    GetClientRect(hwnd, &rc);
    HBRUSH brush =
        reinterpret_cast<HBRUSH>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
    if (brush) {
      FillRect(hdc, &rc, brush);
      return 1;
    }
  }
  return DefWindowProcW(hwnd, msg, wp, lp);
}

struct EnumSearchCtx {
  DWORD pid = 0;
  HWND found = nullptr;
};

}  // namespace

Ms4EmbedHost::Ms4EmbedHost(HWND parent_hwnd,
                           flutter::BinaryMessenger* messenger)
    : parent_hwnd_(parent_hwnd) {
  active_instance_ = this;
  // Ensure parent window clips child regions so Flutter never overpaints MS4.
  LONG_PTR pstyle = GetWindowLongPtrW(parent_hwnd_, GWL_STYLE);
  SetWindowLongPtrW(parent_hwnd_, GWL_STYLE, pstyle | WS_CLIPCHILDREN);

  // Warm Henle Urtext mat color (#E5E0D4 -> BGR 0xD4E0E5)
  bg_brush_ = CreateSolidBrush(RGB(0xE5, 0xE0, 0xD4));

  // Create Windows Job Object so embedded MuseScore 4 exits cleanly if app dies.
  job_handle_ = CreateJobObjectW(nullptr, nullptr);
  if (job_handle_) {
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION jeli{};
    jeli.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    SetInformationJobObject(job_handle_, JobObjectExtendedLimitInformation,
                            &jeli, sizeof(jeli));
  }

  channel_ = std::make_unique<flutter::MethodChannel<flutter::EncodableValue>>(
      messenger, "yunlu/ms4_embed",
      &flutter::StandardMethodCodec::GetInstance());
  channel_->SetMethodCallHandler(
      [this](const auto& call, auto result) {
        HandleMethodCall(call, std::move(result));
      });
}

Ms4EmbedHost::~Ms4EmbedHost() {
  Shutdown();
  if (active_instance_ == this) {
    active_instance_ = nullptr;
  }
}

void Ms4EmbedHost::UnhookEvents() {
  if (event_hook_) {
    UnhookWinEvent(event_hook_);
    event_hook_ = nullptr;
  }
}

bool Ms4EmbedHost::OwnsEditorWindow() const {
  DWORD owner = 0;
  return proc_pid_ != 0 && ms4_hwnd_ && IsWindow(ms4_hwnd_) &&
         GetWindowThreadProcessId(ms4_hwnd_, &owner) && owner == proc_pid_ &&
         proc_handle_ && WaitForSingleObject(proc_handle_, 0) == WAIT_TIMEOUT;
}

bool Ms4EmbedHost::HasUnsavedChanges() const {
  if (!embedded_ || !OwnsEditorWindow()) return false;
  wchar_t title[512] = {};
  int n = GetWindowTextW(ms4_hwnd_, title, 511);
  // MuseScore versions put the modification marker on either side of the title.
  if (n <= 0 || n == 510) return true;
  return std::wstring(title, static_cast<size_t>(n)).find(L'*') != std::wstring::npos;
}

void Ms4EmbedHost::RequestClosePrompt() {
  if (clip_host_hwnd_ && IsWindow(clip_host_hwnd_)) {
    ShowWindow(clip_host_hwnd_, SW_HIDE);
  }
  if (channel_) {
    channel_->InvokeMethod(
        "onRequestClose",
        std::make_unique<flutter::EncodableValue>(flutter::EncodableMap{}));
  }
}

void Ms4EmbedHost::Shutdown() {
  if (parent_hwnd_) {
    KillTimer(parent_hwnd_, kPollTimerId);
    KillTimer(parent_hwnd_, kRefitTimerId);
    KillTimer(parent_hwnd_, kWatchTimerId);
  }
  CloseProcess();
  if (clip_host_hwnd_) {
    DestroyWindow(clip_host_hwnd_);
    clip_host_hwnd_ = nullptr;
  }
  if (job_handle_) {
    CloseHandle(job_handle_);
    job_handle_ = nullptr;
  }
  if (bg_brush_) {
    DeleteObject(bg_brush_);
    bg_brush_ = nullptr;
  }
}

bool Ms4EmbedHost::EnsureClipHostCreated() {
  if (clip_host_hwnd_ && IsWindow(clip_host_hwnd_)) {
    return true;
  }
  HINSTANCE hinst = GetModuleHandleW(nullptr);
  if (!g_clip_class_registered) {
    WNDCLASSW wc{};
    wc.lpfnWndProc = ClipHostWndProc;
    wc.hInstance = hinst;
    wc.hCursor = LoadCursor(nullptr, IDC_ARROW);
    wc.lpszClassName = kClipHostClassName;
    wc.style = CS_HREDRAW | CS_VREDRAW;
    RegisterClassW(&wc);
    g_clip_class_registered = true;
  }
  clip_host_hwnd_ = CreateWindowExW(
      0, kClipHostClassName, L"",
      WS_CHILD | WS_CLIPCHILDREN | WS_CLIPSIBLINGS, 0, 0, 100, 100,
      parent_hwnd_, nullptr, hinst, nullptr);
  if (!clip_host_hwnd_) return false;
  SetWindowLongPtrW(clip_host_hwnd_, GWLP_USERDATA,
                    reinterpret_cast<LONG_PTR>(bg_brush_));
  return true;
}

void Ms4EmbedHost::CloseProcess() {
  if (parent_hwnd_) {
    KillTimer(parent_hwnd_, kPollTimerId);
    KillTimer(parent_hwnd_, kRefitTimerId);
    KillTimer(parent_hwnd_, kWatchTimerId);
  }
  UnhookEvents();
  if (clip_host_hwnd_ && IsWindow(clip_host_hwnd_)) {
    ShowWindow(clip_host_hwnd_, SW_HIDE);
  }
  if (OwnsEditorWindow()) {
    ShowWindow(ms4_hwnd_, SW_HIDE);
  }
  ms4_hwnd_ = nullptr;
  embedded_ = false;
  // Terminate cleanly without posting WM_CLOSE to a detached MS4 window,
  // avoiding a phantom Save modal flashing for 900ms before process kill.
  // Unsaved-changes confirmation is handled cleanly in Graceful Melody's UI.
  if (proc_handle_) {
    if (WaitForSingleObject(proc_handle_, 0) == WAIT_TIMEOUT) {
      TerminateProcess(proc_handle_, 0);
      WaitForSingleObject(proc_handle_, 1000);
    }
    CloseHandle(proc_handle_);
    proc_handle_ = nullptr;
  }
  proc_pid_ = 0;
}

bool Ms4EmbedHost::OpenScore(const std::wstring& exe_path,
                             const std::wstring& file_path, int x, int y,
                             int width, int height, int crop_top,
                             bool visible) {
  const DWORD file_attr = GetFileAttributesW(file_path.c_str());
  if (file_attr == INVALID_FILE_ATTRIBUTES || (file_attr & FILE_ATTRIBUTE_DIRECTORY) ||
      exe_path.empty() || HasUnsavedChanges() || !EnsureClipHostCreated()) {
    return false;
  }

  std::wstring cmd = L"\"" + exe_path + L"\" \"" + file_path + L"\"";
  std::vector<wchar_t> cmd_buf(cmd.begin(), cmd.end());
  cmd_buf.push_back(L'\0');

  STARTUPINFOW si{};
  si.cb = sizeof(si);
  si.dwFlags = STARTF_USESHOWWINDOW;
  si.wShowWindow = SW_SHOWMINNOACTIVE;

  PROCESS_INFORMATION pi{};
  BOOL ok = CreateProcessW(exe_path.c_str(), cmd_buf.data(), nullptr, nullptr,
                           FALSE, 0, nullptr, nullptr, &si, &pi);
  if (!ok) {
    return false;
  }
  if (job_handle_) {
    AssignProcessToJobObject(job_handle_, pi.hProcess);
  }
  CloseHandle(pi.hThread);
  // Keep the current editor attached if the requested executable cannot start.
  CloseProcess();
  rect_x_ = x;
  rect_y_ = y;
  rect_w_ = width;
  rect_h_ = height;
  crop_top_ = crop_top;
  visible_ = visible;
  poll_attempts_ = 0;
  settle_ticks_ = 0;
  force_close_ = false;
  proc_handle_ = pi.hProcess;
  proc_pid_ = pi.dwProcessId;

  // Hook window creation/show/namechange events scoped strictly to proc_pid_
  // so MS4's splash screen ("MuseScore4") is hidden within <1ms at any DPI.
  event_hook_ = SetWinEventHook(EVENT_OBJECT_CREATE, EVENT_OBJECT_NAMECHANGE,
                                nullptr, WinEventThunk, proc_pid_, 0,
                                WINEVENT_OUTOFCONTEXT);

  SetTimer(parent_hwnd_, kPollTimerId, 20, nullptr);
  return true;
}

void Ms4EmbedHost::SetBounds(int x, int y, int width, int height, int crop_top,
                             bool visible) {
  rect_x_ = x;
  rect_y_ = y;
  rect_w_ = width;
  rect_h_ = height;
  crop_top_ = crop_top;
  visible_ = visible;
  ApplyLayout();
}

void Ms4EmbedHost::ApplyLayout() {
  if (!clip_host_hwnd_ || !IsWindow(clip_host_hwnd_)) return;

  if (!visible_ || !embedded_ || !OwnsEditorWindow() ||
      rect_w_ <= 24 || rect_h_ <= 24) {
    ShowWindow(clip_host_hwnd_, SW_HIDE);
    return;
  }

  SetWindowPos(clip_host_hwnd_, HWND_TOP, rect_x_, rect_y_, rect_w_, rect_h_,
               SWP_NOACTIVATE | SWP_SHOWWINDOW);
  ShowWindow(clip_host_hwnd_, SW_SHOWNOACTIVATE);

  int child_y = -crop_top_;
  int child_h = rect_h_ + crop_top_;
  SetWindowPos(ms4_hwnd_, nullptr, 0, child_y, rect_w_, child_h,
               SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED |
                   SWP_SHOWWINDOW);
  RedrawWindow(ms4_hwnd_, nullptr, nullptr,
               RDW_INVALIDATE | RDW_ALLCHILDREN | RDW_UPDATENOW);
}

bool Ms4EmbedHost::IsSplashWindow(HWND hwnd) {
  if (!hwnd || !IsWindow(hwnd)) return false;
  LONG_PTR style = GetWindowLongPtrW(hwnd, GWL_STYLE);
  LONG_PTR ex = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
  // MuseScore 4 splash is strictly a borderless WS_POPUP + WS_EX_TOOLWINDOW
  // titled "MuseScore4" (main window always has WS_CAPTION | WS_THICKFRAME).
  if ((style & (WS_CAPTION | WS_THICKFRAME)) != 0) return false;
  if ((ex & WS_EX_TOOLWINDOW) == 0) return false;
  wchar_t title[128] = {};
  GetWindowTextW(hwnd, title, 127);
  return std::wstring(title) == L"MuseScore4";
}

void Ms4EmbedHost::HideIfSplashWindow(HWND hwnd) {
  if (!IsSplashWindow(hwnd)) return;
  SetWindowRgn(hwnd, CreateRectRgn(0, 0, 0, 0), TRUE);
  SetWindowPos(hwnd, nullptr, -32000, -32000, 0, 0,
               SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_HIDEWINDOW);
  ShowWindowAsync(hwnd, SW_HIDE);
}

void CALLBACK Ms4EmbedHost::WinEventThunk(HWINEVENTHOOK hook, DWORD event,
                                          HWND hwnd, LONG id_object,
                                          LONG id_child, DWORD event_thread,
                                          DWORD event_time) {
  if (id_object != OBJID_WINDOW || id_child != CHILDID_SELF || !hwnd) return;
  if (!active_instance_ || active_instance_->proc_pid_ == 0) return;
  DWORD pid = 0;
  GetWindowThreadProcessId(hwnd, &pid);
  if (pid != active_instance_->proc_pid_) return;
  HideIfSplashWindow(hwnd);
}

BOOL CALLBACK Ms4EmbedHost::EnumWindowsThunk(HWND hwnd, LPARAM lparam) {
  auto* ctx = reinterpret_cast<EnumSearchCtx*>(lparam);
  DWORD pid = 0;
  GetWindowThreadProcessId(hwnd, &pid);
  if (pid != ctx->pid) return TRUE;
  if (!IsWindowVisible(hwnd)) return TRUE;

  wchar_t title[256] = {};
  GetWindowTextW(hwnd, title, 255);
  std::wstring t(title);

  // Immediately hide MuseScore's borderless splash screen at any DPI.
  if (IsSplashWindow(hwnd)) {
    HideIfSplashWindow(hwnd);
    return TRUE;
  }
  if (t.empty() || t == L"MuseScore4" || t == L"_q_titlebar") return TRUE;

  LONG_PTR style = GetWindowLongPtrW(hwnd, GWL_STYLE);
  LONG_PTR ex = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
  if ((style & (WS_CAPTION | WS_THICKFRAME)) == 0) return TRUE;
  if ((ex & WS_EX_TOOLWINDOW) != 0) return TRUE;

  // Use both current rect and GetWindowPlacement normal rect so minimized
  // (SW_SHOWMINNOACTIVE -> IsIconic == TRUE, GetWindowRect == 158x26) main
  // windows are detected reliably instead of timing out!
  RECT rc{};
  GetWindowRect(hwnd, &rc);
  int w = rc.right - rc.left;
  int h = rc.bottom - rc.top;
  WINDOWPLACEMENT wp{};
  wp.length = sizeof(wp);
  if (GetWindowPlacement(hwnd, &wp)) {
    int nw = wp.rcNormalPosition.right - wp.rcNormalPosition.left;
    int nh = wp.rcNormalPosition.bottom - wp.rcNormalPosition.top;
    w = (std::max)(w, nw);
    h = (std::max)(h, nh);
  }

  wchar_t cls[128] = {};
  GetClassNameW(hwnd, cls, 127);
  std::wstring cls_str(cls);
  const bool is_main_class =
      cls_str.find(L"QWindowIcon") != std::wstring::npos ||
      ((GetWindowLongPtrW(hwnd, GWL_STYLE) & WS_OVERLAPPEDWINDOW) != 0);

  if (is_main_class && w >= 700 && h >= 450) {
    ctx->found = hwnd;
    return FALSE;
  }
  return TRUE;
}

bool Ms4EmbedHost::ReportExitedProcess() {
  if (!proc_handle_ || WaitForSingleObject(proc_handle_, 0) != WAIT_OBJECT_0) {
    return false;
  }
  DWORD code = 0;
  const bool normal = embedded_ && GetExitCodeProcess(proc_handle_, &code) && code == 0;
  CloseProcess();
  if (channel_) {
    flutter::EncodableMap payload;
    if (!normal) {
      payload[flutter::EncodableValue("error")] =
          flutter::EncodableValue("Editor exited unexpectedly (code " + std::to_string(code) + ")");
    }
    channel_->InvokeMethod(normal ? "onClosed" : "onError",
                           std::make_unique<flutter::EncodableValue>(std::move(payload)));
  }
  return true;
}

void Ms4EmbedHost::TryAttachProcessWindow() {
  if (!proc_handle_ || proc_pid_ == 0) {
    KillTimer(parent_hwnd_, kPollTimerId);
    return;
  }

  if (ReportExitedProcess()) return;

  ++poll_attempts_;
  EnumSearchCtx ctx{};
  ctx.pid = proc_pid_;
  EnumWindows(EnumWindowsThunk, reinterpret_cast<LPARAM>(&ctx));

  if (ctx.found) {
    // Allow MuseScore 4 ~500ms (25 * 20ms) after its main window first appears
    // so Qt6 finishes opening the score file cleanly before reparenting HWND.
    ++settle_ticks_;
    if (settle_ticks_ < 25) {
      return;
    }
    KillTimer(parent_hwnd_, kPollTimerId);
    UnhookEvents();
    ms4_hwnd_ = ctx.found;

    // Hide before changing style/reparenting so restoring from iconic state
    // never flashes on the user's desktop.
    ShowWindow(ms4_hwnd_, SW_HIDE);

    LONG_PTR style = GetWindowLongPtrW(ms4_hwnd_, GWL_STYLE);
    const LONG_PTR strip_mask = WS_CAPTION | WS_THICKFRAME | WS_POPUP |
                                WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX |
                                WS_BORDER | WS_DLGFRAME | WS_MINIMIZE |
                                WS_MAXIMIZE;
    style = (style & ~strip_mask) | WS_CHILD | WS_VISIBLE;
    SetWindowLongPtrW(ms4_hwnd_, GWL_STYLE, style);

    LONG_PTR ex_style = GetWindowLongPtrW(ms4_hwnd_, GWL_EXSTYLE);
    ex_style &= ~(WS_EX_APPWINDOW | WS_EX_WINDOWEDGE | WS_EX_DLGMODALFRAME);
    SetWindowLongPtrW(ms4_hwnd_, GWL_EXSTYLE, ex_style);

    SetParent(ms4_hwnd_, clip_host_hwnd_);
    if (!OwnsEditorWindow() || GetParent(ms4_hwnd_) != clip_host_hwnd_) {
      CloseProcess();
      if (channel_) {
        flutter::EncodableMap payload;
        payload[flutter::EncodableValue("error")] = flutter::EncodableValue("Editor window attachment failed");
        channel_->InvokeMethod("onError", std::make_unique<flutter::EncodableValue>(std::move(payload)));
      }
      return;
    }
    if (IsIconic(ms4_hwnd_)) {
      ShowWindow(ms4_hwnd_, SW_RESTORE);
    }
    embedded_ = true;
    ApplyLayout();
    SetTimer(parent_hwnd_, kRefitTimerId, 450, nullptr);
    SetTimer(parent_hwnd_, kWatchTimerId, 500, nullptr);

    if (channel_) {
      flutter::EncodableMap payload;
      payload[flutter::EncodableValue("pid")] =
          flutter::EncodableValue(static_cast<int64_t>(proc_pid_));
      channel_->InvokeMethod(
          "onEmbedded",
          std::make_unique<flutter::EncodableValue>(std::move(payload)));
    }
    return;
  }

  // 30 seconds generous max wait (1500 * 20ms)
  if (poll_attempts_ >= 1500) {
    KillTimer(parent_hwnd_, kPollTimerId);
    UnhookEvents();
    if (channel_) {
      flutter::EncodableMap payload;
      payload[flutter::EncodableValue("error")] =
          flutter::EncodableValue("MuseScore 4 main window timeout");
      channel_->InvokeMethod(
          "onError",
          std::make_unique<flutter::EncodableValue>(std::move(payload)));
    }
  }
}

bool Ms4EmbedHost::HandleTimer(UINT_PTR timer_id) {
  if (timer_id == kWatchTimerId) {
    ReportExitedProcess();
    return true;
  }
  if (timer_id == kPollTimerId) {
    TryAttachProcessWindow();
    return true;
  }
  if (timer_id == kRefitTimerId) {
    KillTimer(parent_hwnd_, kRefitTimerId);
    ApplyLayout();
    return true;
  }
  return false;
}

bool Ms4EmbedHost::SendSaveShortcut() {
  if (!embedded_ || !OwnsEditorWindow()) return false;
  if (!IsWindowVisible(ms4_hwnd_) || GetForegroundWindow() != parent_hwnd_) return false;
  SetFocus(ms4_hwnd_);
  const HWND focus = GetFocus();
  if (GetForegroundWindow() != parent_hwnd_ ||
      (focus != ms4_hwnd_ && !IsChild(ms4_hwnd_, focus))) return false;
  INPUT inputs[4] = {};
  inputs[0].type = INPUT_KEYBOARD;
  inputs[0].ki.wVk = VK_CONTROL;
  inputs[1].type = INPUT_KEYBOARD;
  inputs[1].ki.wVk = 'S';
  inputs[2].type = INPUT_KEYBOARD;
  inputs[2].ki.wVk = 'S';
  inputs[2].ki.dwFlags = KEYEVENTF_KEYUP;
  inputs[3].type = INPUT_KEYBOARD;
  inputs[3].ki.wVk = VK_CONTROL;
  inputs[3].ki.dwFlags = KEYEVENTF_KEYUP;
  return SendInput(4, inputs, sizeof(INPUT)) == 4;
}

void Ms4EmbedHost::HandleMethodCall(
    const flutter::MethodCall<flutter::EncodableValue>& call,
    std::unique_ptr<flutter::MethodResult<flutter::EncodableValue>> result) {
  const std::string& method = call.method_name();
  const auto* args = std::get_if<flutter::EncodableMap>(call.arguments());

  if (method == "openScore" && args) {
    std::wstring exe = Utf8ToWide(GetStringArg(*args, "exePath"));
    std::wstring file = Utf8ToWide(GetStringArg(*args, "filePath"));
    int x = GetIntArg(*args, "x", 0);
    int y = GetIntArg(*args, "y", 0);
    int w = GetIntArg(*args, "width", 800);
    int h = GetIntArg(*args, "height", 600);
    int crop_top = GetIntArg(*args, "cropTop", 0);
    bool visible = GetBoolArg(*args, "visible", true);
    bool ok = OpenScore(exe, file, x, y, w, h, crop_top, visible);
    result->Success(flutter::EncodableValue(ok));
    return;
  }

  if (method == "setBounds" && args) {
    int x = GetIntArg(*args, "x", rect_x_);
    int y = GetIntArg(*args, "y", rect_y_);
    int w = GetIntArg(*args, "width", rect_w_);
    int h = GetIntArg(*args, "height", rect_h_);
    int crop_top = GetIntArg(*args, "cropTop", crop_top_);
    bool visible = GetBoolArg(*args, "visible", visible_);
    SetBounds(x, y, w, h, crop_top, visible);
    result->Success(flutter::EncodableValue(true));
    return;
  }

  if (method == "sendSave") {
    result->Success(flutter::EncodableValue(SendSaveShortcut()));
    return;
  }

  if (method == "close") {
    if (HasUnsavedChanges()) {
      result->Success(flutter::EncodableValue(false));
      return;
    }
    CloseProcess();
    result->Success(flutter::EncodableValue(true));
    return;
  }

  if (method == "hasUnsavedChanges") {
    result->Success(flutter::EncodableValue(HasUnsavedChanges()));
    return;
  }

  if (method == "confirmSavedClose" || method == "confirmClose") {
    if (method == "confirmSavedClose" && (!embedded_ || !OwnsEditorWindow() || HasUnsavedChanges())) {
      result->Success(flutter::EncodableValue(false));
      return;
    }
    force_close_ = true;
    CloseProcess();
    if (parent_hwnd_ && IsWindow(parent_hwnd_)) {
      PostMessageW(parent_hwnd_, WM_CLOSE, 0, 0);
    }
    result->Success(flutter::EncodableValue(true));
    return;
  }

  if (method == "getStatus") {
    flutter::EncodableMap out;
    out[flutter::EncodableValue("running")] =
        flutter::EncodableValue(proc_handle_ != nullptr);
    out[flutter::EncodableValue("embedded")] =
        flutter::EncodableValue(embedded_);
    out[flutter::EncodableValue("pid")] =
        flutter::EncodableValue(static_cast<int64_t>(proc_pid_));
    result->Success(flutter::EncodableValue(std::move(out)));
    return;
  }

  result->NotImplemented();
}
