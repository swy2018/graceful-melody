#ifndef RUNNER_MS4_EMBED_HOST_H_
#define RUNNER_MS4_EMBED_HOST_H_

#include <flutter/encodable_value.h>
#include <flutter/method_channel.h>
#include <flutter/standard_method_codec.h>
#include <windows.h>

#include <memory>
#include <string>

// Native Win32 host that embeds bundled MuseScore 4.7.8 seamlessly inside the
// Flutter desktop window as a borderless clipped child HWND with Job-Object
// lifetime guarantees (zero orphan processes).
class Ms4EmbedHost {
 public:
  static constexpr UINT_PTR kPollTimerId = 7419;
  static constexpr UINT_PTR kRefitTimerId = 7420;
  static constexpr UINT_PTR kWatchTimerId = 7421;

  Ms4EmbedHost(HWND parent_hwnd, flutter::BinaryMessenger* messenger);
  ~Ms4EmbedHost();

  // Called from FlutterWindow::MessageHandler on WM_TIMER.
  bool HandleTimer(UINT_PTR timer_id);

  // Called when the top-level window is destroyed.
  void Shutdown();

  // Returns true when embedded MuseScore 4 has unsaved edits ('*' in title).
  bool HasUnsavedChanges() const;

  // True after Dart confirms exit (via confirmClose) so WM_CLOSE proceeds.
  bool IsForceClose() const { return force_close_; }

  // Ask Flutter UI to display the bilingual Save/Discard/Cancel close dialog.
  void RequestClosePrompt();

 private:
  void HandleMethodCall(
      const flutter::MethodCall<flutter::EncodableValue>& call,
      std::unique_ptr<flutter::MethodResult<flutter::EncodableValue>> result);

  bool EnsureClipHostCreated();
  bool OpenScore(const std::wstring& exe_path, const std::wstring& file_path,
                 int x, int y, int width, int height, int crop_top,
                 bool visible);
  void SetBounds(int x, int y, int width, int height, int crop_top,
                 bool visible);
  bool SendSaveShortcut();
  void CloseProcess();
  void UnhookEvents();
  void ApplyLayout();
  void TryAttachProcessWindow();
  bool ReportExitedProcess();
  bool OwnsEditorWindow() const;

  static bool IsSplashWindow(HWND hwnd);
  static void HideIfSplashWindow(HWND hwnd);
  static void CALLBACK WinEventThunk(HWINEVENTHOOK hook, DWORD event, HWND hwnd,
                                     LONG id_object, LONG id_child,
                                     DWORD event_thread, DWORD event_time);
  static BOOL CALLBACK EnumWindowsThunk(HWND hwnd, LPARAM lparam);

  static Ms4EmbedHost* active_instance_;

  HWND parent_hwnd_ = nullptr;
  HWND clip_host_hwnd_ = nullptr;
  HWND ms4_hwnd_ = nullptr;
  HBRUSH bg_brush_ = nullptr;

  HANDLE job_handle_ = nullptr;
  HANDLE proc_handle_ = nullptr;
  DWORD proc_pid_ = 0;
  HWINEVENTHOOK event_hook_ = nullptr;

  int rect_x_ = 0;
  int rect_y_ = 0;
  int rect_w_ = 0;
  int rect_h_ = 0;
  int crop_top_ = 0;
  bool visible_ = false;
  bool embedded_ = false;
  bool force_close_ = false;
  int poll_attempts_ = 0;
  int settle_ticks_ = 0;

  std::unique_ptr<flutter::MethodChannel<flutter::EncodableValue>> channel_;
};

#endif  // RUNNER_MS4_EMBED_HOST_H_
