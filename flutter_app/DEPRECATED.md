# DEPRECATED — Legacy v0.1.x Flutter Workbench Shell

This directory (`flutter_app/`) contains the legacy **v0.1.x** Flutter desktop shell that launched an external MuseScore 4 / Python WebView workflow.

- **Status**: **Deprecated / Archived for reference only** (superseded since v0.2.0 by the unified single-process **C++20 / Qt6 / QML** native application in [`native_studio/`](../native_studio/) compiled into `GracefulMelody.exe`).
- **Build & Shipping**: Not included in the v0.5.0 native executable or installer.
- **Retention**: Preserved intact in the repository (zero source deletion) and kept passing its historical unit tests (`flutter test` — 40/40) for regression reference.
- **Active Native Shell**: See [`native_studio/cpp/gracefulmelodycontroller.cpp`](../native_studio/cpp/gracefulmelodycontroller.cpp) and [`native_studio/qml/GracefulMelodyCentralHost.qml`](../native_studio/qml/GracefulMelodyCentralHost.qml).
