#include <flutter/dart_project.h>
#include <flutter/flutter_view_controller.h>
#include <flutter_windows.h>
#include <windows.h>

#include "flutter_window.h"
#include "utils.h"

int APIENTRY wWinMain(_In_ HINSTANCE instance, _In_opt_ HINSTANCE prev,
                      _In_ wchar_t *command_line, _In_ int show_command) {
  // Attach to console when present (e.g., 'flutter run') or create a
  // new console when running with a debugger.
  if (!::AttachConsole(ATTACH_PARENT_PROCESS) && ::IsDebuggerPresent()) {
    CreateAndAttachConsole();
  }

  // Initialize COM, so that it is available for use in the library and/or
  // plugins.
  ::CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);

  flutter::DartProject project(L"data");

  std::vector<std::string> command_line_arguments =
      GetCommandLineArguments();

  project.set_dart_entrypoint_arguments(std::move(command_line_arguments));

  FlutterWindow window(project);
  RECT work_area{0, 0, 1600, 920};
  ::SystemParametersInfoW(SPI_GETWORKAREA, 0, &work_area, 0);
  HMONITOR monitor = ::MonitorFromPoint(POINT{work_area.left, work_area.top},
                                        MONITOR_DEFAULTTONEAREST);
  UINT dpi = FlutterDesktopGetDpiForMonitor(monitor);
  double scale = dpi > 0 ? (dpi / 96.0) : 1.0;
  unsigned int work_w = static_cast<unsigned int>((work_area.right - work_area.left) / scale);
  unsigned int work_h = static_cast<unsigned int>((work_area.bottom - work_area.top) / scale);
  unsigned int init_w = work_w > 1860 ? 1800 : (work_w > 100 ? work_w - 40 : 1480);
  unsigned int init_h = work_h > 1060 ? 1020 : (work_h > 80 ? work_h - 40 : 900);
  unsigned int init_x = work_w > init_w ? (work_w - init_w) / 2 : 16;
  unsigned int init_y = work_h > init_h ? (work_h - init_h) / 2 : 12;
  Win32Window::Point origin(init_x, init_y);
  Win32Window::Size size(init_w, init_h);
  if (!window.Create(L"\u4E1D\u7AF9\u96C5\u97F5 \u2014 Graceful Melody", origin, size)) {
    return EXIT_FAILURE;
  }
  window.SetQuitOnClose(true);

  ::MSG msg;
  while (::GetMessage(&msg, nullptr, 0, 0)) {
    ::TranslateMessage(&msg);
    ::DispatchMessage(&msg);
  }

  ::CoUninitialize();
  return EXIT_SUCCESS;
}
