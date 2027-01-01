"""Idempotent source-level fusion patcher for 丝竹雅韵 (Graceful Melody) v0.3.0.
Applies surgical C++20/Qt6/QML/Theme/Typography/Branding hooks directly onto
the MuseScore 4.7.8 tree at gm_v2_native/MuseScore so the app compiles into a
single native commercial-grade GracefulMelody.exe where 丝竹雅韵 is the sole
shell and MuseScore's 60fps engraving core runs invisibly inside.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
NATIVE_STUDIO = REPO_ROOT / "native_studio"
MS_ROOT = Path(os.environ.get("GM_MUSESCORE_SRC", str(REPO_ROOT.parent / "gm_v2_native" / "MuseScore")))


def _replace_once(path: Path, old: str, new: str, *, marker: str | None = None) -> None:
    text = path.read_text(encoding="utf-8")
    check = marker if marker is not None else new
    if check in text:
        print(f"  [SKIP] already patched: {path.relative_to(MS_ROOT)}")
        return
    if old not in text:
        raise RuntimeError(f"Patch target not found in {path}:\n{old[:280]}")
    updated = text.replace(old, new, 1)
    path.write_text(updated, encoding="utf-8", newline="\n")
    print(f"  [OK]   patched: {path.relative_to(MS_ROOT)}")


def copy_native_files() -> None:
    gm_dir = MS_ROOT / "src" / "appshell" / "qml" / "MuseScore" / "AppShell" / "GracefulMelody"
    gm_dir.mkdir(parents=True, exist_ok=True)

    for src in (
        NATIVE_STUDIO / "cpp" / "gracefulmelodycontroller.h",
        NATIVE_STUDIO / "cpp" / "gracefulmelodycontroller_internal.h",
        NATIVE_STUDIO / "cpp" / "gracefulmelodycontroller.cpp",
        NATIVE_STUDIO / "cpp" / "gracefulmelodycontroller_librarian.cpp",
        NATIVE_STUDIO / "cpp" / "gracefulmelodycontroller_services.cpp",
        NATIVE_STUDIO / "cpp" / "gracefulmelodycontroller_selftest.cpp",
        NATIVE_STUDIO / "qml" / "GracefulMelodyCentralHost.qml",
        NATIVE_STUDIO / "qml" / "GracefulMelodyStudioCheckBox.qml",
        NATIVE_STUDIO / "qml" / "GracefulMelodyStudioPartCombo.qml",
        NATIVE_STUDIO / "qml" / "GracefulMelodyOmrComparePane.qml",
        NATIVE_STUDIO / "qml" / "GracefulMelodyMode0RefinePanel.qml",
        NATIVE_STUDIO / "qml" / "GracefulMelodyMode1ImportPanel.qml",
        NATIVE_STUDIO / "qml" / "GracefulMelodyMode2LibrarianPanel.qml",
        NATIVE_STUDIO / "qml" / "GracefulMelodyMode3JianpuPanel.qml",
        NATIVE_STUDIO / "qml" / "GracefulMelodyMode4SymbolPanel.qml",
        NATIVE_STUDIO / "qml" / "GracefulMelodyOverlays.qml",
        NATIVE_STUDIO / "qml" / "GracefulMelodyLeftRail.qml",
        NATIVE_STUDIO / "qml" / "GracefulMelodyAboutModal.qml",
        NATIVE_STUDIO / "qml" / "GracefulMelodyExtensionsModal.qml",
        NATIVE_STUDIO / "qml" / "GracefulMelodyTitleBar.qml",
    ):
        shutil.copy2(src, gm_dir / src.name)

    logo_src = REPO_ROOT / "assets" / "brand" / "app_logo.png"
    if not logo_src.is_file():
        logo_src = REPO_ROOT / "flutter_app" / "assets" / "brand" / "app_logo.png"
    shutil.copy2(logo_src, gm_dir / "app_logo.png")

    # Keep Windows AppTitleBar.qml in sync as a thin mirror (Main.qml uses GracefulMelodyTitleBar directly on both Win & macOS)
    titlebar_dst = MS_ROOT / "src" / "appshell" / "qml" / "MuseScore" / "AppShell" / "platform" / "win" / "AppTitleBar.qml"
    shutil.copy2(NATIVE_STUDIO / "qml" / "GracefulMelodyTitleBar.qml", titlebar_dst)

    # Replace Windows .ico, macOS .icns, AND ALL runtime PNG app icons (taskbar / Dock / Alt+Tab / dialogs!)
    # AND touch windows_icons.rc & app.qrc so Ninja always recompiles the embedded icon resources!
    ico_src = REPO_ROOT / "installer" / "assets" / "app_icon.ico"
    app_icon_dir = MS_ROOT / "share" / "icons" / "AppIcon"
    if ico_src.is_file():
        shutil.copy2(ico_src, app_icon_dir / "MS4_AppIcon.ico")
        for sub_ico in (
            MS_ROOT / "share" / "icons" / "MsczIcon" / "MS4_MsczIcon.ico",
            MS_ROOT / "share" / "icons" / "MscxIcon" / "MS4_MscxIcon.ico",
        ):
            if sub_ico.parent.is_dir():
                shutil.copy2(ico_src, sub_ico)

    try:
        from PIL import Image

        base_img = Image.open(logo_src).convert("RGBA")
        for sz in (16, 24, 32, 48, 64, 96, 128, 256, 512, 1024, 2048):
            dst_png = app_icon_dir / f"MS4_AppIcon_{sz}x{sz}.png"
            if dst_png.exists() or sz in (48, 96, 128, 256, 512):
                base_img.resize((sz, sz), Image.Resampling.LANCZOS).save(dst_png)
        # Emit native macOS .icns bundle icon directly from app_logo.png
        base_img.resize((1024, 1024), Image.Resampling.LANCZOS).save(app_icon_dir / "MS4_AppIcon.icns", format="ICNS")
    except Exception as exc:
        print(f"  [WARN] PIL resize/icns fallback ({exc}); copying logo directly to MS4_AppIcon_96x96.png")
        shutil.copy2(logo_src, app_icon_dir / "MS4_AppIcon_96x96.png")

    for rc_file in (
        MS_ROOT / "share" / "icons" / "windows_icons.rc",
        MS_ROOT / "src" / "app" / "app.qrc",
    ):
        if rc_file.is_file():
            rc_file.touch()

    print("  [OK]   copied v0.4.0 C++/QML unified shell files, AppTitleBar, and ALL taskbar/EXE brand icons")


def patch_themes_and_canvas() -> None:
    # 1. Optional Dark Studio Chrome (brightened charcoal so labels stay crisp and legible)
    dark_cfg = """{
    "background_primary_color": "#2C3038",
    "background_secondary_color": "#353A44",
    "popup_background_color": "#3D434F",
    "text_field_color": "#23272E",
    "accent_color": "#C44557",
    "stroke_color": "#4A5260",
    "button_color": "#454D5C",
    "font_primary_color": "#F7F8FA",
    "font_secondary_color": "#CBD1DC",
    "link_color": "#F09AA6",
    "focus_color": "#DF6274",

    "border_width": 0,
    "navigation_control_border_width": 2.0,

    "accent_opacity_normal": 0.94,
    "accent_opacity_hover": 0.80,
    "accent_opacity_hit": 1.0,

    "button_opacity_normal": 0.96,
    "button_opacity_hover": 0.82,
    "button_opacity_hit": 1.0,

    "item_opacity_disabled": 0.42
}
"""
    (MS_ROOT / "src" / "app" / "configs" / "dark.cfg").write_text(dark_cfg, encoding="utf-8", newline="\n")

    # 2. Default Warm Vienna Urtext Light Theme (Option A: #F7F4EE alabaster + #9E2A3B seal vermilion + #1C1917 ink)
    light_cfg = """{
    "background_primary_color": "#F7F4EE",
    "background_secondary_color": "#EFECE4",
    "popup_background_color": "#FFFFFF",
    "text_field_color": "#FFFFFF",
    "accent_color": "#9E2A3B",
    "stroke_color": "#E2DBD0",
    "button_color": "#EAE4D8",
    "font_primary_color": "#1C1917",
    "font_secondary_color": "#6B655D",
    "link_color": "#9E2A3B",
    "focus_color": "#B33648",

    "border_width": 0,
    "navigation_control_border_width": 2.0,

    "accent_opacity_normal": 0.96,
    "accent_opacity_hover": 0.86,
    "accent_opacity_hit": 1.0,

    "button_opacity_normal": 0.94,
    "button_opacity_hover": 0.82,
    "button_opacity_hit": 1.0,

    "item_opacity_disabled": 0.40
}
"""
    (MS_ROOT / "src" / "app" / "configs" / "light.cfg").write_text(light_cfg, encoding="utf-8", newline="\n")
    print("  [OK]   wrote v0.3.0 light.cfg (Default High-Contrast Urtext Light) and dark.cfg")

    # 3. Default UI Theme = LIGHT + Windows ClearType-hinted Microsoft YaHei UI @ 13px!
    ui_cfg = MS_ROOT / "src" / "framework" / "ui" / "internal" / "uiconfiguration.cpp"
    _replace_once(
        ui_cfg,
        "    settings()->setDefaultValue(UI_CURRENT_THEME_CODE_KEY, Val(DARK_THEME_CODE));",
        "    settings()->setDefaultValue(UI_CURRENT_THEME_CODE_KEY, Val(LIGHT_THEME_CODE));",
        marker="setDefaultValue(UI_CURRENT_THEME_CODE_KEY, Val(LIGHT_THEME_CODE))",
    )
    _replace_once(
        ui_cfg,
        "    return preferredThemeCode.empty() ? DARK_THEME_CODE : preferredThemeCode;",
        "    return preferredThemeCode.empty() ? LIGHT_THEME_CODE : preferredThemeCode;",
        marker="preferredThemeCode.empty() ? LIGHT_THEME_CODE",
    )
    _replace_once(
        ui_cfg,
        '''void UiConfiguration::correctUserFontIfNeeded()
{
    QString userFontFamily = QString::fromStdString(fontFamily());
    if (!QFontDatabase::hasFamily(userFontFamily)) {
        std::string fallbackFontFamily = defaultFontFamily();
        LOGI() << "The user font " << userFontFamily << " is missing, we will use the fallback font " << fallbackFontFamily;

        setFontFamily(fallbackFontFamily);
    }
}''',
        '''void UiConfiguration::correctUserFontIfNeeded()
{
    QString userFontFamily = QString::fromStdString(fontFamily());
    if (!QFontDatabase::hasFamily(userFontFamily) || userFontFamily == QStringLiteral("Noto Sans SC")) {
        std::string fallbackFontFamily = defaultFontFamily();
        LOGI() << "Migrating UI font from " << userFontFamily << " to " << fallbackFontFamily;

        setFontFamily(fallbackFontFamily);
    }
}''',
        marker='userFontFamily == QStringLiteral("Noto Sans SC")',
    )
    # Upgrade already-patched Windows tree that had gmWinFamily without Q_OS_MAC PingFang SC
    ui_cfg_txt = ui_cfg.read_text(encoding="utf-8")
    old_win_font_block = '''    static const QString defaultWinFamily = "Segoe UI";
    if (QFontDatabase::hasFamily(defaultWinFamily)) {
        return defaultWinFamily.toStdString();
    }
#endif'''
    new_win_mac_font_block = '''    static const QString defaultWinFamily = "Segoe UI";
    if (QFontDatabase::hasFamily(defaultWinFamily)) {
        return defaultWinFamily.toStdString();
    }
#elif defined(Q_OS_MAC)
    static const QString gmMacFamily = "PingFang SC";
    if (QFontDatabase::hasFamily(gmMacFamily)) {
        return gmMacFamily.toStdString();
    }
#endif'''
    if old_win_font_block in ui_cfg_txt and 'gmMacFamily = "PingFang SC"' not in ui_cfg_txt:
        ui_cfg.write_text(ui_cfg_txt.replace(old_win_font_block, new_win_mac_font_block, 1), encoding="utf-8", newline="\n")
        print("  [OK]   upgraded uiconfiguration.cpp with macOS PingFang SC fallback")
    _replace_once(
        ui_cfg,
        '''#ifdef Q_OS_WIN
    static const QString defaultWinFamily = "Segoe UI";

    if (QFontDatabase::hasFamily(defaultWinFamily)) {
        return defaultWinFamily.toStdString();
    }
#endif''',
        '''#ifdef Q_OS_WIN
    // Graceful Melody v0.3.0: ClearType grid-hinted Microsoft YaHei UI for crisp, uniform CJK+Latin!
    static const QString gmWinFamily = "Microsoft YaHei UI";
    if (QFontDatabase::hasFamily(gmWinFamily)) {
        return gmWinFamily.toStdString();
    }
    static const QString defaultWinFamily = "Segoe UI";
    if (QFontDatabase::hasFamily(defaultWinFamily)) {
        return defaultWinFamily.toStdString();
    }
#elif defined(Q_OS_MAC)
    static const QString gmMacFamily = "PingFang SC";
    if (QFontDatabase::hasFamily(gmMacFamily)) {
        return gmMacFamily.toStdString();
    }
#endif''',
        marker='gmMacFamily = "PingFang SC"',
    )
    _replace_once(
        ui_cfg,
        '''int UiConfiguration::defaultFontSize() const
{
    return 12;
}''',
        '''int UiConfiguration::defaultFontSize() const
{
    return 13;
}''',
        marker="int UiConfiguration::defaultFontSize() const\n{\n    return 13;\n}",
    )

    # 4. Warm Archival Ivory Paper (#FFFDF8) on Soft Sandstone Light Desk (#E2DCD0) / Matte Dark Desk (#1A1D23)
    not_cfg = MS_ROOT / "src" / "notation" / "internal" / "notationconfiguration.cpp"
    _replace_once(
        not_cfg,
        '    settings()->setDefaultValue(LIGHT_SCORE_BACKGROUND_COLOR, Val(QColor("#BCC1CC")));',
        '    settings()->setDefaultValue(LIGHT_SCORE_BACKGROUND_COLOR, Val(QColor("#E2DCD0")));',
    )
    _replace_once(
        not_cfg,
        '    settings()->setDefaultValue(DARK_SCORE_BACKGROUND_COLOR, Val(QColor("#27272B")));',
        '    settings()->setDefaultValue(DARK_SCORE_BACKGROUND_COLOR, Val(QColor("#1A1D23")));',
    )
    _replace_once(
        not_cfg,
        '    settings()->setDefaultValue(FOREGROUND_COLOR, Val(QColor("#f9f9f9")));',
        '    settings()->setDefaultValue(FOREGROUND_COLOR, Val(QColor("#FFFDF8")));',
    )
    _replace_once(
        not_cfg,
        '    settings()->setDefaultValue(DEFAULT_ZOOM_TYPE, Val(ZoomType::Percentage));',
        '''#ifdef Q_OS_MAC
    // Graceful Melody: macOS Retina displays (13"–16" MacBooks @ 127+ DPI) overflow 2-page spreads at 100%,
    // causing the right studio panel to cover Page 2; dynamic TwoPages fit keeps both pages fully visible
    // and smoothly reflows whenever the window or right studio panel is resized or collapsed.
    settings()->setDefaultValue(DEFAULT_ZOOM_TYPE, Val(ZoomType::TwoPages));
#else
    settings()->setDefaultValue(DEFAULT_ZOOM_TYPE, Val(ZoomType::Percentage));
#endif''',
        marker="Val(ZoomType::TwoPages)",
    )

    # 5. Default language = zh_CN + live QTranslator reload on language switch (zero-restart native menus!)
    lang_cfg = MS_ROOT / "src" / "framework" / "languages" / "internal" / "languagesconfiguration.cpp"
    _replace_once(
        lang_cfg,
        '    settings()->setDefaultValue(LANGUAGE_KEY, Val(SYSTEM_LANGUAGE_CODE.toStdString()));',
        '    settings()->setDefaultValue(LANGUAGE_KEY, Val("zh_CN"));',
    )
    lang_svc = MS_ROOT / "src" / "framework" / "languages" / "internal" / "languagesservice.cpp"
    _replace_once(
        lang_svc,
        '''    languageCode.ch.onReceive(this, [this, activeLanguageCode](const QString& newLanguageCode) {
        //! NOTE To change the language at the moment, a restart is required
        m_restartRequiredToApplyLanguage = newLanguageCode != activeLanguageCode;
        m_restartRequiredToApplyLanguageChanged.send(m_restartRequiredToApplyLanguage);
    });''',
        '''    languageCode.ch.onReceive(this, [this, activeLanguageCode](const QString& newLanguageCode) {
        // Graceful Melody v1.0.0: Reload official MuseScore QTranslators live so native menus update immediately!
        setCurrentLanguage(newLanguageCode);
        m_restartRequiredToApplyLanguage = newLanguageCode != activeLanguageCode;
        m_restartRequiredToApplyLanguageChanged.send(m_restartRequiredToApplyLanguage);
    });''',
        marker="Reload official MuseScore QTranslators live",
    )


def patch_app_boot_and_identity() -> None:
    # 1. Executable & Bundle identity: GracefulMelody.exe (Windows) & GracefulMelody.app (macOS)
    #    Keep ALL macOS install targets aligned to GracefulMelody.app (never split across mscore.app!)
    setup_cfg = MS_ROOT / "SetupConfigure.cmake"
    if setup_cfg.is_file():
        _replace_once(
            setup_cfg,
            '    set(Mscore_SHARE_NAME      "mscore.app/")',
            '    set(Mscore_SHARE_NAME      "GracefulMelody.app/")',
            marker='set(Mscore_SHARE_NAME      "GracefulMelody.app/")',
        )
    get_paths = MS_ROOT / "buildscripts" / "cmake" / "GetPaths.cmake"
    if get_paths.is_file():
        _replace_once(
            get_paths,
            "    set(INSTALL_SUBDIR mscore.app/Contents/MacOS/)",
            "    set(INSTALL_SUBDIR GracefulMelody.app/Contents/MacOS/)",
            marker="set(INSTALL_SUBDIR GracefulMelody.app/Contents/MacOS/)",
        )
    mac_integ = MS_ROOT / "src" / "macos_integration" / "CMakeLists.txt"
    if mac_integ.is_file():
        _replace_once(
            mac_integ,
            "    BUNDLE DESTINATION mscore.app/Contents/PlugIns",
            "    BUNDLE DESTINATION GracefulMelody.app/Contents/PlugIns",
            marker="BUNDLE DESTINATION GracefulMelody.app/Contents/PlugIns",
        )
        _replace_once(
            mac_integ,
            'set(the_appex_path "${CMAKE_INSTALL_PREFIX}/mscore.app/Contents/PlugIns/MuseScoreQuickLookPreviewExtension.appex")',
            'set(the_appex_path "${CMAKE_INSTALL_PREFIX}/GracefulMelody.app/Contents/PlugIns/MuseScoreQuickLookPreviewExtension.appex")',
            marker='GracefulMelody.app/Contents/PlugIns/MuseScoreQuickLookPreviewExtension.appex',
        )

    app_cmake = MS_ROOT / "src" / "app" / "CMakeLists.txt"
    _replace_once(
        app_cmake,
        "    set(EXECUTABLE_NAME ${MUSE_APP_NAME}${MUSE_APP_VERSION_MAJOR})",
        "    set(EXECUTABLE_NAME GracefulMelody)",
    )
    # Upgrade already-patched trees whose MACOSX_BUNDLE_COPYRIGHT had an unescaped '&' (invalid plist XML)
    app_cmake_txt = app_cmake.read_text(encoding="utf-8")
    upgraded_cmake_txt, n_cr = re.subn(
        r'set\(MACOSX_BUNDLE_COPYRIGHT "[^"]* & MuseScore Limited\."\)',
        'set(MACOSX_BUNDLE_COPYRIGHT "Copyright © 2026 Wanyan Su (GPL-3.0) &amp; MuseScore Limited.")',
        app_cmake_txt,
        count=1,
    )
    if n_cr and upgraded_cmake_txt != app_cmake_txt:
        app_cmake.write_text(upgraded_cmake_txt, encoding="utf-8", newline="\n")
        print("  [OK]   upgraded app/CMakeLists.txt MACOSX_BUNDLE_COPYRIGHT with XML-escaped &amp;")
    _replace_once(
        app_cmake,
        '''elseif(OS_IS_MAC)

    set(MACOSX_BUNDLE_GUI_IDENTIFIER ${MUSE_APP_GUI_IDENTIFIER})
    set(MACOSX_BUNDLE_BUNDLE_NAME ${MUSE_APP_TITLE})
    set(MACOSX_BUNDLE_LONG_VERSION_STRING ${MUSE_APP_VERSION})
    set(MACOSX_BUNDLE_SHORT_VERSION_STRING ${MUSE_APP_VERSION})
    set(MACOSX_BUNDLE_BUNDLE_VERSION ${CMAKE_BUILD_NUMBER})
    set(MACOSX_BUNDLE_COPYRIGHT "Copyright © 1999-2026 MuseScore Limited. Published under the GNU General Public License version 3.")''',
        '''elseif(OS_IS_MAC)

    set(EXECUTABLE_NAME GracefulMelody)
    set(MACOSX_BUNDLE_GUI_IDENTIFIER "com.gracefulmelody.studio")
    set(MACOSX_BUNDLE_BUNDLE_NAME "GracefulMelody")
    set(MACOSX_BUNDLE_LONG_VERSION_STRING "1.0.0-beta2")
    set(MACOSX_BUNDLE_SHORT_VERSION_STRING "1.0.0-beta2")
    set(MACOSX_BUNDLE_BUNDLE_VERSION ${CMAKE_BUILD_NUMBER})
    set(MACOSX_BUNDLE_COPYRIGHT "Copyright © 2026 Wanyan Su (GPL-3.0) &amp; MuseScore Limited.")''',
        marker='&amp; MuseScore Limited.',
    )
    _replace_once(
        app_cmake,
        '''if (OS_IS_MAC)
    include(${PROJECT_SOURCE_DIR}/share/icons/SetupIconComposerIcon.cmake)
    target_setup_iconcomposer_icon(MuseScoreStudio "${PROJECT_SOURCE_DIR}/share/icons/AppIcon/AppIcon.icon")

    set_target_properties(MuseScoreStudio PROPERTIES
        MACOSX_BUNDLE_INFO_PLIST ${PROJECT_SOURCE_DIR}/buildscripts/packaging/macOS/Info.plist.in
        XCODE_ATTRIBUTE_PRODUCT_BUNDLE_IDENTIFIER ${MACOSX_BUNDLE_GUI_IDENTIFIER}
    )
endif (OS_IS_MAC)''',
        '''if (OS_IS_MAC)
    set(GM_MAC_ICNS "${PROJECT_SOURCE_DIR}/share/icons/AppIcon/MS4_AppIcon.icns")
    set_source_files_properties(${GM_MAC_ICNS} PROPERTIES MACOSX_PACKAGE_LOCATION "Resources")
    target_sources(MuseScoreStudio PRIVATE ${GM_MAC_ICNS})
    set(MACOSX_BUNDLE_ICON_FILE "MS4_AppIcon.icns")
    set(MACOSX_BUNDLE_ICON_NAME "MS4_AppIcon")

    set_target_properties(MuseScoreStudio PROPERTIES
        MACOSX_BUNDLE_INFO_PLIST ${PROJECT_SOURCE_DIR}/buildscripts/packaging/macOS/Info.plist.in
        MACOSX_BUNDLE_ICON_FILE "MS4_AppIcon.icns"
        XCODE_ATTRIBUTE_PRODUCT_BUNDLE_IDENTIFIER ${MACOSX_BUNDLE_GUI_IDENTIFIER}
    )
endif (OS_IS_MAC)''',
        marker='set(GM_MAC_ICNS "${PROJECT_SOURCE_DIR}/share/icons/AppIcon/MS4_AppIcon.icns")',
    )

    # 2. Isolated settings namespace + crisp ClearType Microsoft YaHei UI 10pt app font!
    main_cpp = MS_ROOT / "src" / "app" / "main.cpp"
    _replace_once(
        main_cpp,
        "#include <QApplication>",
        "#include <QApplication>\n#include <QFont>\n#include <QFontDatabase>\n#include <QIcon>",
        marker="#include <QIcon>",
    )
    _replace_once(
        main_cpp,
        '''#ifdef MUSE_APP_UNSTABLE
    QCoreApplication::setApplicationName("MuseScore4Development");
#else
    QCoreApplication::setApplicationName("MuseScore4");
#endif
    QCoreApplication::setOrganizationName("MuseScore");
    QCoreApplication::setOrganizationDomain("musescore.org");
    QCoreApplication::setApplicationVersion(MUSE_APP_VERSION);''',
        '''    QCoreApplication::setApplicationName("GracefulMelody");
    QCoreApplication::setOrganizationName("GracefulMelody");
    QCoreApplication::setOrganizationDomain("graceful-melody.local");
    QCoreApplication::setApplicationVersion("1.0.0-beta2");''',
        marker='QCoreApplication::setApplicationName("GracefulMelody")',
    )
    # Keep applicationVersion in sync across incremental version bumps (-> 1.0.0-beta2)
    _replace_once(
        main_cpp,
        '    QCoreApplication::setOrganizationDomain("graceful-melody.local");',
        '''    QCoreApplication::setOrganizationDomain("graceful-melody.local");
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        const QString qaName = QStringLiteral("GracefulMelodyQA_%1").arg(QCoreApplication::applicationPid());
        QCoreApplication::setOrganizationName(qaName);
        QCoreApplication::setApplicationName(qaName);
    }''',
        marker="GracefulMelodyQA_%1",
    )
    # Keep applicationVersion in sync across ALL incremental version bumps (regex, never stale!)
    main_txt = main_cpp.read_text(encoding="utf-8")
    new_stmt = 'QCoreApplication::setApplicationVersion("1.0.0-beta2");'
    updated_txt, n_sub = re.subn(
        r'QCoreApplication::setApplicationVersion\("[^"]+"\);',
        new_stmt,
        main_txt,
        count=1,
    )
    if n_sub and updated_txt != main_txt:
        main_cpp.write_text(updated_txt, encoding="utf-8", newline="\n")
        print("  [OK]   bumped main.cpp applicationVersion -> 1.0.0-beta2")
    # Upgrade already-patched main.cpp BEFORE fresh-tree insertion so re-runs stay strictly idempotent!
    main_txt2 = main_cpp.read_text(encoding="utf-8")
    old_font_blk = '''    // Graceful Melody v0.4.0: ClearType-hinted Microsoft YaHei UI + bespoke 丝竹雅韵 taskbar window icon!
    {
        QGuiApplication::setWindowIcon(QIcon(QStringLiteral(":/resources/appIcon.png")));
        if (QFontDatabase::hasFamily(QStringLiteral("Microsoft YaHei UI"))) {
            QFont appFont(QStringLiteral("Microsoft YaHei UI"), 10);
            appFont.setStyleStrategy(QFont::PreferAntialias);
            QApplication::setFont(appFont);
        }
        QQuickWindow::setTextRenderType(QQuickWindow::NativeTextRendering);
    }'''
    new_font_blk = '''    // Wire official GracefulOMR Pro Serverless GPU endpoint out-of-the-box (Windows & macOS),
    // while keeping offline QA selftests and explicit user/enterprise overrides completely untouched.
    if (!qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")
        && !qEnvironmentVariableIsSet("GRACEFUL_OMR_OFFICIAL_ENDPOINT")
        && !qEnvironmentVariableIsSet("SYMSCORE_EXTERNAL_OMR_URL")) {
        qputenv("GRACEFUL_OMR_OFFICIAL_ENDPOINT", "https://gracefu-gateway-jjmigjaasd.ap-southeast-1.fcapp.run");
    }

    // Graceful Melody v1.0.0: Crisp cross-platform CJK+Latin UI font + bespoke 丝竹雅韵 app icon!
    {
        QGuiApplication::setWindowIcon(QIcon(QStringLiteral(":/resources/appIcon.png")));
#ifdef Q_OS_MAC
        if (QFontDatabase::hasFamily(QStringLiteral("PingFang SC"))) {
            QFont appFont(QStringLiteral("PingFang SC"), 13);
            appFont.setStyleStrategy(QFont::PreferAntialias);
            QApplication::setFont(appFont);
        }
#else
        if (QFontDatabase::hasFamily(QStringLiteral("Microsoft YaHei UI"))) {
            QFont appFont(QStringLiteral("Microsoft YaHei UI"), 10);
            appFont.setStyleStrategy(QFont::PreferAntialias);
            QApplication::setFont(appFont);
        }
#endif
        QQuickWindow::setTextRenderType(QQuickWindow::NativeTextRendering);
    }'''
    if old_font_blk in main_txt2:
        if "GRACEFUL_OMR_OFFICIAL_ENDPOINT" in main_txt2:
            main_cpp.write_text(main_txt2.replace("\n" + old_font_blk, "", 1), encoding="utf-8", newline="\n")
            print("  [OK]   cleaned stale legacy v0.4.0 font block from main.cpp")
        else:
            main_cpp.write_text(main_txt2.replace(old_font_blk, new_font_blk, 1), encoding="utf-8", newline="\n")
            print("  [OK]   upgraded main.cpp with macOS PingFang SC & default GracefulOMR Pro endpoint")
    _replace_once(
        main_cpp,
        "    fixSslBackend();",
        "    fixSslBackend();\n\n" + new_font_blk,
        marker="GRACEFUL_OMR_OFFICIAL_ENDPOINT",
    )

    # 3. ZERO SplashScreen (0ms splash) + non-intrusive off-monitor QA self-test flag
    guiapp_cpp = MS_ROOT / "src" / "app" / "internal" / "guiapp.cpp"
    _replace_once(
        guiapp_cpp,
        "#ifdef MUE_ENABLE_SPLASHSCREEN\n    if (multiwindowsProvider()->windowCount() == 1) { // first",
        "#if 0 // Graceful Melody: zero splash screen for instant commercial startup\n    if (multiwindowsProvider()->windowCount() == 1) { // first",
        marker="Graceful Melody: zero splash screen",
    )
    _replace_once(
        guiapp_cpp,
        '''    QObject::connect(engine, &QQmlApplicationEngine::objectCreated, qApp, [](QObject* obj, const QUrl&) {
        QQuickWindow* w = dynamic_cast<QQuickWindow*>(obj);''',
        '''    QObject::connect(engine, &QQmlApplicationEngine::objectCreated, qApp, [](QObject* obj, const QUrl&) {
        QQuickWindow* w = dynamic_cast<QQuickWindow*>(obj);
        if (w && qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
            w->setFlag(Qt::WindowDoesNotAcceptFocus, true);
            w->setGeometry(-24000, -24000, 1920, 1080);
        }''',
        marker="GRACEFUL_MELODY_SELFTEST_DIR",
    )

    # 4. Suppress FirstLaunchSetup & WelcomeDialog + boot straight into NOTATION_URI (0ms HomePage!)
    as_cfg = MS_ROOT / "src" / "appshell" / "internal" / "appshellconfiguration.cpp"
    _replace_once(
        as_cfg,
        "    settings()->setDefaultValue(HAS_COMPLETED_FIRST_LAUNCH_SETUP, Val(false));",
        "    settings()->setDefaultValue(HAS_COMPLETED_FIRST_LAUNCH_SETUP, Val(true));",
    )
    _replace_once(
        as_cfg,
        "    settings()->setDefaultValue(WELCOME_DIALOG_SHOW_ON_STARTUP_KEY, Val(true));",
        "    settings()->setDefaultValue(WELCOME_DIALOG_SHOW_ON_STARTUP_KEY, Val(false));",
    )

    startup_cpp = MS_ROOT / "src" / "appshell" / "internal" / "startupscenario.cpp"
    _replace_once(
        startup_cpp,
        "#include <QCoreApplication>",
        "#include <QCoreApplication>\n#include <QDir>\n#include <QFileInfo>",
        marker="#include <QFileInfo>",
    )
    _replace_once(
        startup_cpp,
        '''static const Uri& startupPageUri(StartupModeType modeType)
{
    switch (modeType) {
    case StartupModeType::StartEmpty:
    case StartupModeType::StartWithNewScore:
    case StartupModeType::Recovery:
        return HOME_URI;
    case StartupModeType::StartWithScore:
    case StartupModeType::ContinueLastSession:
        return NOTATION_URI;
    }

    return HOME_URI;
}''',
        '''static const Uri& startupPageUri(StartupModeType modeType)
{
    Q_UNUSED(modeType);
    // Graceful Melody v0.3.0: ALWAYS boot straight into unified 丝竹雅韵 engraving workspace!
    return NOTATION_URI;
}''',
        marker="ALWAYS boot straight into unified",
    )
    _replace_once(
        startup_cpp,
        '''    switch (modeType) {
    case StartupModeType::StartEmpty:
        break;''',
        '''    switch (modeType) {
    case StartupModeType::StartEmpty: {
        // Graceful Melody: immediately open bundled demo Canon in 60fps canvas on clean launch!
        const QString appDir = QCoreApplication::applicationDirPath();
        const QStringList demos = {
            QDir::cleanPath(appDir + "/../assets/demo_canon.mscz"),
            QDir::cleanPath(appDir + "/assets/demo_canon.mscz"),
            QDir::cleanPath(appDir + "/../Resources/assets/demo_canon.mscz"),
            QDir::cleanPath(appDir + "/../runtime/app/assets/demo_canon.mscz"),
            QDir::cleanPath(appDir + "/../Resources/runtime/app/assets/demo_canon.mscz"),
            QDir::cleanPath(appDir + "/runtime/app/assets/demo_canon.mscz"),
        };
        for (const QString& d : demos) {
            if (QFileInfo::exists(d)) {
                openScore(project::ProjectFile(muse::io::path_t(d)));
                break;
            }
        }
    } break;''',
        marker="demo_canon.mscz",
    )
    # Upgrade already-patched startupscenario.cpp to include macOS .app Resources paths
    st_txt = startup_cpp.read_text(encoding="utf-8")
    if "../Resources/assets/demo_canon.mscz" not in st_txt and 'QDir::cleanPath(appDir + "/assets/demo_canon.mscz"),' in st_txt:
        startup_cpp.write_text(
            st_txt.replace(
                'QDir::cleanPath(appDir + "/assets/demo_canon.mscz"),',
                'QDir::cleanPath(appDir + "/assets/demo_canon.mscz"),\n            QDir::cleanPath(appDir + "/../Resources/assets/demo_canon.mscz"),\n            QDir::cleanPath(appDir + "/../Resources/runtime/app/assets/demo_canon.mscz"),',
                1,
            ),
            encoding="utf-8",
            newline="\n",
        )
        print("  [OK]   upgraded startupscenario.cpp with macOS Resources demo paths")
    _replace_once(
        startup_cpp,
        '''void StartupScenario::showStartupDialogsIfNeed(StartupModeType modeType)
{
    TRACEFUNC;

    if (m_activeUpdateCheckCount != 0) {
        return;
    }''',
        '''void StartupScenario::showStartupDialogsIfNeed(StartupModeType modeType)
{
    TRACEFUNC;
    Q_UNUSED(modeType);
    // Graceful Melody: never interrupt startup with FirstLaunchSetup / WelcomeDialog / MuseSampler nags
    return;

    if (m_activeUpdateCheckCount != 0) {
        return;
    }''',
        marker="never interrupt startup with FirstLaunchSetup",
    )

    # 5. Window Title Branding + Default Dialog Title (eradicate "MuseScore Studio" in ALL dialogs!)
    title_cpp = MS_ROOT / "src" / "appshell" / "qml" / "MuseScore" / "AppShell" / "mainwindowtitleprovider.cpp"
    _replace_once(
        title_cpp,
        '        setTitle(muse::qtrc("appshell", "MuseScore Studio"));',
        '        setTitle(QStringLiteral("丝竹雅韵 · Graceful Melody"));',
    )
    _replace_once(
        title_cpp,
        '    setTitle(notation->projectNameAndPartName());',
        '    setTitle(QStringLiteral("丝竹雅韵 · ") + notation->projectNameAndPartName());',
    )
    base_app_cpp = MS_ROOT / "src" / "framework" / "global" / "internal" / "baseapplication.cpp"
    _replace_once(
        base_app_cpp,
        '''String BaseApplication::appTitle()
{
#ifdef MUSE_APP_TITLE
#ifdef MUSE_APP_UNSTABLE
    return String::fromAscii(MUSE_APP_TITLE) + u" Development";
#else
    return String::fromAscii(MUSE_APP_TITLE);
#endif
#else
    return String();
#endif
}''',
        '''String BaseApplication::appTitle()
{
    // Graceful Melody: ensure every native Qt/Muse dialog inherits our brand title, never "MuseScore Studio"!
    return String(u"\\u4E1D\\u7AF9\\u96C5\\u97F5 \\u00B7 Graceful Melody");
}''',
        marker='u"\\u4E1D\\u7AF9\\u96C5\\u97F5 \\u00B7 Graceful Melody"',
    )

    # 6. ERADICATE ALL UPSTREAM ADS, MUSEHUB PROMOS, MUSESOUNDS UPSELLS, UPSTREAM UPDATE NAGS & TOUR POPUPS!
    # 6a. StartupScenario::runOnSplashScreen(): stop phoning home to updates.musescore.org / musesounds.latest.xml
    _replace_once(
        startup_cpp,
        '''    if (appUpdateScenario() && appUpdateScenario()->needCheckForUpdate()) {
        appUpdateScenario()->checkForUpdate(/*manual*/ false);
    }

    if (museSoundsUpdateScenario() && museSoundsUpdateScenario()->needCheckForUpdate()) {
        museSoundsUpdateScenario()->checkForUpdate(/*manual*/ false);
    }''',
        '''    // Graceful Melody: never phone home to updates.musescore.org or fetch MuseHub Holiday Sale promo feeds!''',
        marker="never phone home to updates.musescore.org",
    )

    # 6b. ProjectActionsController::doFinishOpenProject(): kill the 1000ms delayed MuseHub Holiday Sale popup!
    proj_ctrl = MS_ROOT / "src" / "project" / "internal" / "projectactionscontroller.cpp"
    _replace_once(
        proj_ctrl,
        '''    //! Show MuseSounds / MuseSampler update if need
    auto showUpdateNotification = [=]() {
        QTimer::singleShot(1000, [this]() {
            if (museSoundsCheckUpdateScenario()->hasUpdate()) {
                museSoundsCheckUpdateScenario()->showUpdate();
            } else if (!museSamplerCheckStatusScenario()->alreadyChecked()) {
                museSamplerCheckStatusScenario()->checkAndShowStatusIfNeed();
            }
        });
    };

    const Uri notationPageUri = resolveNotationPageUri();

    if (interactive()->isOpened(notationPageUri).val) {
        showUpdateNotification();
    } else {
        async::Channel<Uri> opened = interactive()->opened();
        opened.onReceive(this, [=](const Uri&) {
            async::Async::call(this, [=]() {
                async::Channel<Uri> mut = opened;
                mut.disconnect(this);

                showUpdateNotification();
            });
        });
    }''',
        '''    // Graceful Melody: zero MuseHub promo / MuseSounds upsell / MuseSampler update popups after opening scores!
    const Uri notationPageUri = resolveNotationPageUri();''',
        marker="zero MuseHub promo / MuseSounds upsell",
    )

    # 6c. MuseSoundsConfiguration: hard-disable "Show occasional MuseHub promotions" regardless of saved user INI!
    ms_cfg = MS_ROOT / "src" / "musesounds" / "internal" / "musesoundsconfiguration.cpp"
    _replace_once(
        ms_cfg,
        "    settings()->setDefaultValue(CHECK_FOR_MUSESOUNDS_UPDATE_KEY, Val(true));",
        "    settings()->setDefaultValue(CHECK_FOR_MUSESOUNDS_UPDATE_KEY, Val(false));",
        marker="setDefaultValue(CHECK_FOR_MUSESOUNDS_UPDATE_KEY, Val(false))",
    )
    _replace_once(
        ms_cfg,
        '''bool MuseSoundsConfiguration::needCheckForMuseSoundsUpdate() const
{
    return settings()->value(CHECK_FOR_MUSESOUNDS_UPDATE_KEY).toBool();
}''',
        '''bool MuseSoundsConfiguration::needCheckForMuseSoundsUpdate() const
{
    // Graceful Melody: permanently disable MuseHub commercial promotions / sale banners
    return false;
}''',
        marker="permanently disable MuseHub commercial promotions",
    )

    # 6d. MuseSoundsCheckUpdateService & Scenario: hard no-op so no network call or ReleaseInfo promo dialog can ever trigger
    ms_svc = MS_ROOT / "src" / "musesounds" / "internal" / "musesoundscheckupdateservice.cpp"
    _replace_once(
        ms_svc,
        '''Ret MuseSoundsCheckUpdateService::needCheckForUpdate() const
{
    if (!configuration()->needCheckForMuseSoundsUpdate()) {
        return false;
    }''',
        '''Ret MuseSoundsCheckUpdateService::needCheckForUpdate() const
{
    return false;
    if (!configuration()->needCheckForMuseSoundsUpdate()) {
        return false;
    }''',
        marker="Ret MuseSoundsCheckUpdateService::needCheckForUpdate() const\n{\n    return false;",
    )
    _replace_once(
        ms_svc,
        '''        if (configuration()->museSoundsCheckForUpdateTestMode()) {
            return resolve(m_lastCheckResult);
        }''',
        '''        // Graceful Melody: never contact updates.musescore.org for MuseHub promo feeds
        m_lastCheckResult.ret = make_ret(Err::NoUpdate);
        return resolve(m_lastCheckResult);
        if (configuration()->museSoundsCheckForUpdateTestMode()) {
            return resolve(m_lastCheckResult);
        }''',
        marker="never contact updates.musescore.org for MuseHub promo feeds",
    )
    ms_scen = MS_ROOT / "src" / "musesounds" / "internal" / "musesoundscheckupdatescenario.cpp"
    _replace_once(
        ms_scen,
        '''bool MuseSoundsCheckUpdateScenario::needCheckForUpdate() const
{
    return configuration()->needCheckForMuseSoundsUpdate();
}

void MuseSoundsCheckUpdateScenario::checkForUpdate(bool manual)
{
    if (m_checkInProgress) {
        return;
    }''',
        '''bool MuseSoundsCheckUpdateScenario::needCheckForUpdate() const
{
    return false;
}

void MuseSoundsCheckUpdateScenario::checkForUpdate(bool manual)
{
    Q_UNUSED(manual);
    return;
    if (m_checkInProgress) {
        return;
    }''',
        marker="bool MuseSoundsCheckUpdateScenario::needCheckForUpdate() const\n{\n    return false;\n}",
    )
    _replace_once(
        ms_scen,
        '''bool MuseSoundsCheckUpdateScenario::hasUpdate() const
{
    if (m_checkInProgress || !service()->needCheckForUpdate()) {
        return false;
    }''',
        '''bool MuseSoundsCheckUpdateScenario::hasUpdate() const
{
    return false;
    if (m_checkInProgress || !service()->needCheckForUpdate()) {
        return false;
    }''',
        marker="bool MuseSoundsCheckUpdateScenario::hasUpdate() const\n{\n    return false;",
    )
    _replace_once(
        ms_scen,
        '''muse::Ret MuseSoundsCheckUpdateScenario::showUpdate()
{
    const RetVal<ReleaseInfo>& lastCheckResult = service()->lastCheckResult();''',
        '''muse::Ret MuseSoundsCheckUpdateScenario::showUpdate()
{
    return make_ok();
    const RetVal<ReleaseInfo>& lastCheckResult = service()->lastCheckResult();''',
        marker="muse::Ret MuseSoundsCheckUpdateScenario::showUpdate()\n{\n    return make_ok();",
    )

    # 6e. MuseSamplerCheckStatusScenario: silence all "Open MuseHub / Quit & launch MuseHub" popups
    msamp_scen = MS_ROOT / "src" / "musesounds" / "internal" / "musesamplercheckstatusscenario.cpp"
    _replace_once(
        msamp_scen,
        '''void MuseSamplerCheckStatusScenario::checkAndShowStatusIfNeed()
{
    if (multiwindowsProvider()->windowCount() != 1) {''',
        '''void MuseSamplerCheckStatusScenario::checkAndShowStatusIfNeed()
{
    m_alreadyChecked = true;
    return;
    if (multiwindowsProvider()->windowCount() != 1) {''',
        marker="void MuseSamplerCheckStatusScenario::checkAndShowStatusIfNeed()\n{\n    m_alreadyChecked = true;\n    return;",
    )

    # 6f. Upstream MuseScore AppUpdate (updates.musescore.org): disable completely (Graceful Melody uses its own GitHub updater!)
    upd_cfg = MS_ROOT / "src" / "framework" / "update" / "internal" / "updateconfiguration.cpp"
    _replace_once(
        upd_cfg,
        '''bool UpdateConfiguration::isAppUpdatable() const
{
    return true;
}''',
        '''bool UpdateConfiguration::isAppUpdatable() const
{
    // Graceful Melody uses its own GitHub Releases updater, never upstream musescore.org updater!
    return false;
}''',
        marker="Graceful Melody uses its own GitHub Releases updater",
    )
    _replace_once(
        upd_cfg,
        '''bool UpdateConfiguration::needCheckForUpdate() const
{
    return settings()->value(CHECK_FOR_UPDATE_KEY).toBool();
}''',
        '''bool UpdateConfiguration::needCheckForUpdate() const
{
    return false;
}''',
        marker="bool UpdateConfiguration::needCheckForUpdate() const\n{\n    return false;\n}",
    )
    upd_scen = MS_ROOT / "src" / "framework" / "update" / "internal" / "appupdatescenario.cpp"
    _replace_once(
        upd_scen,
        '''bool AppUpdateScenario::needCheckForUpdate() const
{
    return configuration()->needCheckForUpdate();
}

void AppUpdateScenario::checkForUpdate(bool manual)
{
    if (m_checkInProgress) {
        return;
    }''',
        '''bool AppUpdateScenario::needCheckForUpdate() const
{
    return false;
}

void AppUpdateScenario::checkForUpdate(bool manual)
{
    Q_UNUSED(manual);
    return;
    if (m_checkInProgress) {
        return;
    }''',
        marker="bool AppUpdateScenario::needCheckForUpdate() const\n{\n    return false;\n}",
    )

    # 6g. ToursProvider: silence floating "Try Online Sounds" / MuseHub guided tour popups
    tours_cpp = MS_ROOT / "src" / "framework" / "tours" / "internal" / "toursprovider.cpp"
    _replace_once(
        tours_cpp,
        '''void ToursProvider::showTour(const Tour& tour)
{
    m_tour = tour;''',
        '''void ToursProvider::showTour(const Tour& tour)
{
    Q_UNUSED(tour);
    return;
    m_tour = tour;''',
        marker="void ToursProvider::showTour(const Tour& tour)\n{\n    Q_UNUSED(tour);\n    return;",
    )

    # 6h. True Merged Menu Architecture: Pure native File/Edit/View/Add/Format/Tools/Help (zero separate pill menu!),
    #     Graceful Melody commands integrated by category, Plugins folded into Tools, original Help->About MuseScore kept!
    app_menu_h = MS_ROOT / "src" / "appshell" / "qml" / "MuseScore" / "AppShell" / "appmenumodel.h"
    _replace_once(
        app_menu_h,
        '#include "global/iglobalconfiguration.h"',
        '#include "global/iglobalconfiguration.h"\n#include "languages/ilanguagesconfiguration.h"',
        marker="languages/ilanguagesconfiguration.h",
    )
    _replace_once(
        app_menu_h,
        "    muse::GlobalInject<muse::ui::IUiConfiguration> uiConfiguration;",
        "    muse::GlobalInject<muse::ui::IUiConfiguration> uiConfiguration;\n    muse::GlobalInject<muse::languages::ILanguagesConfiguration> languagesConfiguration;",
        marker="ILanguagesConfiguration> languagesConfiguration;",
    )
    # Remove any legacy makeGracefulMenu() declaration from an earlier patch pass
    h_text = app_menu_h.read_text(encoding="utf-8")
    if "    muse::uicomponents::MenuItem* makeGracefulMenu();\n" in h_text:
        app_menu_h.write_text(
            h_text.replace("    muse::uicomponents::MenuItem* makeGracefulMenu();\n", ""),
            encoding="utf-8",
            newline="\n",
        )
        print("  [OK]   cleaned legacy makeGracefulMenu() from appmenumodel.h")
    _replace_once(
        app_menu_h,
        "    muse::uicomponents::MenuItem* makeFileMenu();",
        "    bool isZhMenuLang() const;\n    muse::uicomponents::MenuItem* makeGmMenuItem(const QString& id, const QString& zhTitle, const QString& enTitle);\n    muse::uicomponents::MenuItem* makeFileMenu();",
        marker="makeGmMenuItem(",
    )
    _replace_once(
        app_menu_h,
        "    muse::uicomponents::MenuItem* makeDiagnosticsMenu();",
        "    muse::uicomponents::MenuItem* makeDiagnosticsMenu();\n    bool m_gmConnectionsSetup = false;",
        marker="m_gmConnectionsSetup",
    )

    app_menu = MS_ROOT / "src" / "appshell" / "qml" / "MuseScore" / "AppShell" / "appmenumodel.cpp"
    # Clean up legacy makeGracefulMenu() / replaced about-musescore if upgrading an already-patched tree
    am_text = app_menu.read_text(encoding="utf-8")
    am_changed = False
    if "        makeGracefulMenu(),\n        makeFileMenu()," in am_text:
        am_text = am_text.replace("        makeGracefulMenu(),\n        makeFileMenu(),", "        makeFileMenu(),", 1)
        am_changed = True
    legacy_gm_menu_start = am_text.find("MenuItem* AppMenuModel::makeGracefulMenu()\n{")
    if legacy_gm_menu_start >= 0:
        legacy_gm_menu_end = am_text.find("\nMenuItem* AppMenuModel::makeFileMenu()\n{", legacy_gm_menu_start)
        if legacy_gm_menu_end > legacy_gm_menu_start:
            am_text = am_text[:legacy_gm_menu_start] + am_text[legacy_gm_menu_end + 1:]
            am_changed = True
    legacy_about = '    helpItems << makeGmMenuItem("gm-open-about", QStringLiteral("关于丝竹雅韵与检查更新…"), QStringLiteral("About Graceful Melody & Updates…"));'
    if legacy_about in am_text:
        am_text = am_text.replace(legacy_about, '    helpItems << makeMenuItem("about-musescore", MenuItemRole::AboutRole);', 1)
        am_changed = True
    if am_changed:
        app_menu.write_text(am_text, encoding="utf-8", newline="\n")
        print("  [OK]   upgraded appmenumodel.cpp (removed separate 丝竹工坊 menu & restored original Help->About MuseScore)")

    _replace_once(
        app_menu,
        '''        makeMenuItem("file-save"),
        makeMenuItem("file-save-as"),
        makeMenuItem("file-save-to-cloud"),
        makeMenu(TranslatableString("appshell/menu/file", "Save o&ther"), makeSaveOtherSubItems()),
        makeMenu(TranslatableString("appshell/menu/file", "Pu&blish online"), makePublishOnlineSubItems()),''',
        '''        makeMenuItem("file-save"),
        makeMenuItem("file-save-as"),
        makeMenu(TranslatableString("appshell/menu/file", "Save o&ther"), makeSaveOtherSubItems()),''',
        marker='makeMenuItem("file-save-as"),\n        makeMenu(TranslatableString("appshell/menu/file", "Save o&ther")',
    )
    _replace_once(
        app_menu,
        '''    MenuItemList items {
        makeFileMenu(),
        makeEditMenu(),
        makeViewMenu(),
        makeAddMenu(),
        makeFormatMenu(),
        makeToolsMenu(),
        makePluginsMenu()
    };''',
        '''    MenuItemList items {
        makeFileMenu(),
        makeEditMenu(),
        makeViewMenu(),
        makeAddMenu(),
        makeFormatMenu(),
        makeToolsMenu()
    };''',
        marker='        makeToolsMenu()\n    };',
    )
    # Upgrade already-patched appmenumodel.cpp from std::function recursive disposeTree to parent-guarded iterative stack
    am_uaf_txt = app_menu.read_text(encoding="utf-8")
    old_dispose_blk = '''    // Dispose prior MenuItem* trees safely on live language reloads (prevents QObject leaks!)
    const MenuItemList prevItems = this->items();
    setItems(items);
    if (!prevItems.empty()) {
        std::function<void(MenuItem*)> disposeTree = [&](MenuItem* node) {
            if (!node) return;
            for (MenuItem* child : node->subitems()) {
                disposeTree(child);
            }
            node->deleteLater();
        };
        for (MenuItem* oldItem : prevItems) {
            disposeTree(oldItem);
        }
    }'''
    new_dispose_blk = '''    // Dispose prior AppMenuModel-owned MenuItem* trees safely on live language reloads
    // (strictly skips WorkspacesMenuModel-owned live children whose parent() != this!)
    const MenuItemList prevItems = this->items();
    setItems(items);
    if (!prevItems.empty()) {
        QList<MenuItem*> stack;
        stack.reserve(prevItems.size());
        for (MenuItem* rootOld : prevItems) {
            if (rootOld && rootOld->parent() == this) {
                stack.append(rootOld);
            }
        }
        while (!stack.isEmpty()) {
            MenuItem* node = stack.takeLast();
            if (!node || node->parent() != this) continue;
            for (MenuItem* child : node->subitems()) {
                if (child && child->parent() == this) {
                    stack.append(child);
                }
            }
            node->deleteLater();
        }
    }'''
    if old_dispose_blk in am_uaf_txt:
        app_menu.write_text(am_uaf_txt.replace(old_dispose_blk, new_dispose_blk, 1), encoding="utf-8", newline="\n")
        print("  [OK]   upgraded appmenumodel.cpp dispose stack with parent()==this guard")
    _replace_once(
        app_menu,
        '''    setItems(items);

    setupConnections();''',
        new_dispose_blk + '''

    setupConnections();''',
        marker="strictly skips WorkspacesMenuModel-owned live children",
    )
    _replace_once(
        app_menu,
        '''void AppMenuModel::setupConnections()
{''',
        '''void AppMenuModel::setupConnections()
{
    if (m_gmConnectionsSetup) {
        return;
    }
    m_gmConnectionsSetup = true;
    if (languagesConfiguration()) {
        languagesConfiguration()->currentLanguageCode().ch.onReceive(this, [this](const QString&) {
            AppMenuModel::load();
        }, muse::async::Asyncable::Mode::SetReplace);
    }''',
        marker="if (m_gmConnectionsSetup)",
    )
    # Upgrade already-patched tree from virtual load() -> non-virtual AppMenuModel::load() to avoid duplicate connects
    am_reload_txt = app_menu.read_text(encoding="utf-8")
    if "languagesConfiguration()->currentLanguageCode().ch.onReceive(this, [this](const QString&) {\n            load();\n        }" in am_reload_txt:
        app_menu.write_text(
            am_reload_txt.replace(
                "languagesConfiguration()->currentLanguageCode().ch.onReceive(this, [this](const QString&) {\n            load();\n        }",
                "languagesConfiguration()->currentLanguageCode().ch.onReceive(this, [this](const QString&) {\n            AppMenuModel::load();\n        }",
                1,
            ),
            encoding="utf-8",
            newline="\n",
        )
        print("  [OK]   upgraded appmenumodel.cpp language reload to non-virtual AppMenuModel::load()")

    # Ensure Alt/keyboard menu navigation resets cleanly when a custom gm-* menu item is triggered!
    nav_menu_cpp = MS_ROOT / "src" / "appshell" / "qml" / "MuseScore" / "AppShell" / "navigableappmenumodel.cpp"
    _replace_once(
        nav_menu_cpp,
        '''void NavigableAppMenuModel::handleMenuItem(const QString& itemId)
{
    resetNavigation();
    restoreMUNavigationSystemState();

    AppMenuModel::handleMenuItem(itemId);
}''',
        '''void NavigableAppMenuModel::handleMenuItem(const QString& itemId)
{
    resetNavigation();
    restoreMUNavigationSystemState();
    if (itemId.startsWith(QStringLiteral("gm-"))) {
        return;
    }

    AppMenuModel::handleMenuItem(itemId);
}''',
        marker='if (itemId.startsWith(QStringLiteral("gm-")))',
    )
    _replace_once(
        app_menu,
        '''#include "appmenumodel.h"''',
        '''#include "appmenumodel.h"
#include <QCoreApplication>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QHash>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>''',
        marker="#include <QJsonDocument>",
    )
    _replace_once(
        app_menu,
        '''MenuItem* AppMenuModel::makeFileMenu()
{''',
        '''static QString gmTranslateMenuPair(const QString& rawLang, const QString& zhTitle, const QString& enTitle)
{
    const QString low = rawLang.trimmed().toLower().replace(QLatin1Char('-'), QLatin1Char('_'));
    QString norm = QStringLiteral("en");
    if (low.isEmpty() || low == QStringLiteral("system") || low == QStringLiteral("zh")
        || low == QStringLiteral("zh_cn") || low == QStringLiteral("zh_hans") || low == QStringLiteral("zh_sg")) {
        return zhTitle;
    } else if (low == QStringLiteral("zh_tw") || low == QStringLiteral("zh_hk") || low == QStringLiteral("zh_hant")) {
        norm = QStringLiteral("zh_TW");
    } else if (low == QStringLiteral("en") || low.startsWith(QStringLiteral("en_"))) {
        return enTitle;
    } else if (low == QStringLiteral("ja") || low.startsWith(QStringLiteral("ja_"))) {
        norm = QStringLiteral("ja");
    } else if (low == QStringLiteral("ko") || low.startsWith(QStringLiteral("ko_"))) {
        norm = QStringLiteral("ko");
    } else if (low == QStringLiteral("fr") || low.startsWith(QStringLiteral("fr_"))) {
        norm = QStringLiteral("fr");
    } else if (low == QStringLiteral("de") || low.startsWith(QStringLiteral("de_"))) {
        norm = QStringLiteral("de");
    } else if (low == QStringLiteral("it") || low.startsWith(QStringLiteral("it_"))) {
        norm = QStringLiteral("it");
    } else if (low == QStringLiteral("es") || low.startsWith(QStringLiteral("es_"))) {
        norm = QStringLiteral("es");
    } else if (low == QStringLiteral("ru") || low.startsWith(QStringLiteral("ru_"))) {
        norm = QStringLiteral("ru");
    } else {
        return enTitle;
    }
    static bool s_loaded = false;
    static QHash<QString, QHash<QString, QString>> s_tables;
    if (!s_loaded) {
        s_loaded = true;
        const QString appDir = QCoreApplication::applicationDirPath();
        const QString devRoot = qEnvironmentVariable("GRACEFUL_MELODY_DEV_ROOT").trimmed();
        QStringList cands;
        if (!devRoot.isEmpty()) cands << QDir::cleanPath(devRoot + QStringLiteral("/knowledge/i18n/ui_strings.json"));
        cands << QDir::cleanPath(appDir + QStringLiteral("/../runtime/app/knowledge/i18n/ui_strings.json"))
              << QDir::cleanPath(appDir + QStringLiteral("/runtime/app/knowledge/i18n/ui_strings.json"))
              << QDir::cleanPath(appDir + QStringLiteral("/../Resources/runtime/app/knowledge/i18n/ui_strings.json"))
              << QDir::cleanPath(appDir + QStringLiteral("/../knowledge/i18n/ui_strings.json"));
        for (const QString& p : cands) {
            if (!QFileInfo::exists(p)) continue;
            QFile f(p);
            if (!f.open(QIODevice::ReadOnly)) continue;
            const QJsonArray arr = QJsonDocument::fromJson(f.readAll()).object().value(QStringLiteral("entries")).toArray();
            static const QStringList kExtra = {
                QStringLiteral("zh_TW"), QStringLiteral("ja"), QStringLiteral("ko"),
                QStringLiteral("fr"), QStringLiteral("de"), QStringLiteral("it"),
                QStringLiteral("es"), QStringLiteral("ru"),
            };
            for (const QJsonValue& rv : arr) {
                const QJsonObject obj = rv.toObject();
                const QString z = obj.value(QStringLiteral("zh_CN")).toString();
                const QString e = obj.value(QStringLiteral("en")).toString();
                const QString pk = z + QChar(0x1F) + e;
                for (const QString& lc : kExtra) {
                    const QString v = obj.value(lc).toString();
                    if (v.isEmpty()) continue;
                    auto& tbl = s_tables[lc];
                    tbl.insert(pk, v);
                    if (!e.isEmpty() && !tbl.contains(e)) tbl.insert(e, v);
                }
            }
            break;
        }
    }
    const auto itLang = s_tables.constFind(norm);
    if (itLang != s_tables.constEnd()) {
        const auto& tbl = itLang.value();
        auto it = tbl.constFind(zhTitle + QChar(0x1F) + enTitle);
        if (it != tbl.constEnd()) return it.value();
        it = tbl.constFind(enTitle);
        if (it != tbl.constEnd()) return it.value();
    }
    return (norm == QStringLiteral("zh_TW")) ? zhTitle : enTitle;
}

bool AppMenuModel::isZhMenuLang() const
{
    if (!languagesConfiguration()) {
        return true;
    }
    const QString code = languagesConfiguration()->currentLanguageCode().val.toLower();
    return code.isEmpty() || code.startsWith(QStringLiteral("zh")) || code == QStringLiteral("system");
}

MenuItem* AppMenuModel::makeGmMenuItem(const QString& id, const QString& zhTitle, const QString& enTitle)
{
    MenuItem* item = new MenuItem(this);
    UiAction action;
    action.code = id.toStdString();
    const QString curCode = languagesConfiguration() ? languagesConfiguration()->currentLanguageCode().val : QStringLiteral("zh_CN");
    action.title = TranslatableString::untranslatable(gmTranslateMenuPair(curCode, zhTitle, enTitle));
    item->setAction(action);
    item->setId(id);
    UiActionState state;
    state.enabled = true;
    item->setState(state);
    item->setSelectable(true);
    return item;
}

MenuItem* AppMenuModel::makeFileMenu()
{''',
        marker="MenuItem* AppMenuModel::makeGmMenuItem(",
    )
    # Upgrade already-patched appmenumodel.cpp if it has legacy binary isZhMenuLang makeGmMenuItem
    am_cur2 = app_menu.read_text(encoding="utf-8")
    old_mk_gm = '''MenuItem* AppMenuModel::makeGmMenuItem(const QString& id, const QString& zhTitle, const QString& enTitle)
{
    MenuItem* item = new MenuItem(this);
    UiAction action;
    action.code = id.toStdString();
    action.title = TranslatableString::untranslatable(isZhMenuLang() ? zhTitle : enTitle);'''
    if old_mk_gm in am_cur2 and "gmTranslateMenuPair(" not in am_cur2:
        helper_fn = '''static QString gmTranslateMenuPair(const QString& rawLang, const QString& zhTitle, const QString& enTitle)
{
    const QString low = rawLang.trimmed().toLower().replace(QLatin1Char('-'), QLatin1Char('_'));
    QString norm = QStringLiteral("en");
    if (low.isEmpty() || low == QStringLiteral("system") || low == QStringLiteral("zh")
        || low == QStringLiteral("zh_cn") || low == QStringLiteral("zh_hans") || low == QStringLiteral("zh_sg")) {
        return zhTitle;
    } else if (low == QStringLiteral("zh_tw") || low == QStringLiteral("zh_hk") || low == QStringLiteral("zh_hant")) {
        norm = QStringLiteral("zh_TW");
    } else if (low == QStringLiteral("en") || low.startsWith(QStringLiteral("en_"))) {
        return enTitle;
    } else if (low == QStringLiteral("ja") || low.startsWith(QStringLiteral("ja_"))) {
        norm = QStringLiteral("ja");
    } else if (low == QStringLiteral("ko") || low.startsWith(QStringLiteral("ko_"))) {
        norm = QStringLiteral("ko");
    } else if (low == QStringLiteral("fr") || low.startsWith(QStringLiteral("fr_"))) {
        norm = QStringLiteral("fr");
    } else if (low == QStringLiteral("de") || low.startsWith(QStringLiteral("de_"))) {
        norm = QStringLiteral("de");
    } else if (low == QStringLiteral("it") || low.startsWith(QStringLiteral("it_"))) {
        norm = QStringLiteral("it");
    } else if (low == QStringLiteral("es") || low.startsWith(QStringLiteral("es_"))) {
        norm = QStringLiteral("es");
    } else if (low == QStringLiteral("ru") || low.startsWith(QStringLiteral("ru_"))) {
        norm = QStringLiteral("ru");
    } else {
        return enTitle;
    }
    static bool s_loaded = false;
    static QHash<QString, QHash<QString, QString>> s_tables;
    if (!s_loaded) {
        s_loaded = true;
        const QString appDir = QCoreApplication::applicationDirPath();
        const QString devRoot = qEnvironmentVariable("GRACEFUL_MELODY_DEV_ROOT").trimmed();
        QStringList cands;
        if (!devRoot.isEmpty()) cands << QDir::cleanPath(devRoot + QStringLiteral("/knowledge/i18n/ui_strings.json"));
        cands << QDir::cleanPath(appDir + QStringLiteral("/../runtime/app/knowledge/i18n/ui_strings.json"))
              << QDir::cleanPath(appDir + QStringLiteral("/runtime/app/knowledge/i18n/ui_strings.json"))
              << QDir::cleanPath(appDir + QStringLiteral("/../Resources/runtime/app/knowledge/i18n/ui_strings.json"))
              << QDir::cleanPath(appDir + QStringLiteral("/../knowledge/i18n/ui_strings.json"));
        for (const QString& p : cands) {
            if (!QFileInfo::exists(p)) continue;
            QFile f(p);
            if (!f.open(QIODevice::ReadOnly)) continue;
            const QJsonArray arr = QJsonDocument::fromJson(f.readAll()).object().value(QStringLiteral("entries")).toArray();
            static const QStringList kExtra = {
                QStringLiteral("zh_TW"), QStringLiteral("ja"), QStringLiteral("ko"),
                QStringLiteral("fr"), QStringLiteral("de"), QStringLiteral("it"),
                QStringLiteral("es"), QStringLiteral("ru"),
            };
            for (const QJsonValue& rv : arr) {
                const QJsonObject obj = rv.toObject();
                const QString z = obj.value(QStringLiteral("zh_CN")).toString();
                const QString e = obj.value(QStringLiteral("en")).toString();
                const QString pk = z + QChar(0x1F) + e;
                for (const QString& lc : kExtra) {
                    const QString v = obj.value(lc).toString();
                    if (v.isEmpty()) continue;
                    auto& tbl = s_tables[lc];
                    tbl.insert(pk, v);
                    if (!e.isEmpty() && !tbl.contains(e)) tbl.insert(e, v);
                }
            }
            break;
        }
    }
    const auto itLang = s_tables.constFind(norm);
    if (itLang != s_tables.constEnd()) {
        const auto& tbl = itLang.value();
        auto it = tbl.constFind(zhTitle + QChar(0x1F) + enTitle);
        if (it != tbl.constEnd()) return it.value();
        it = tbl.constFind(enTitle);
        if (it != tbl.constEnd()) return it.value();
    }
    return (norm == QStringLiteral("zh_TW")) ? zhTitle : enTitle;
}

'''
        new_mk_gm = helper_fn + '''MenuItem* AppMenuModel::makeGmMenuItem(const QString& id, const QString& zhTitle, const QString& enTitle)
{
    MenuItem* item = new MenuItem(this);
    UiAction action;
    action.code = id.toStdString();
    const QString curCode = languagesConfiguration() ? languagesConfiguration()->currentLanguageCode().val : QStringLiteral("zh_CN");
    action.title = TranslatableString::untranslatable(gmTranslateMenuPair(curCode, zhTitle, enTitle));'''
        app_menu.write_text(am_cur2.replace(old_mk_gm, new_mk_gm, 1), encoding="utf-8", newline="\n")
        print("  [OK]   upgraded appmenumodel.cpp to 10-language ui_strings.json lookup")
    # File menu: add Paper/Photo OMR Intake right under Open, plus Quick Export PDF & Repair XML beside Export
    _replace_once(
        app_menu,
        '''        makeMenuItem("file-open"),
        makeMenu(TranslatableString("appshell/menu/file", "Open &recent"), recentScoresList, "menu-file-open", openRecentEnabled),''',
        '''        makeMenuItem("file-open"),
        makeGmMenuItem("gm-mode-intake", QStringLiteral("纸谱 / 拍照识谱 (OMR 进谱)…"), QStringLiteral("Paper / Photo OMR Intake…")),
        makeMenu(TranslatableString("appshell/menu/file", "Open &recent"), recentScoresList, "menu-file-open", openRecentEnabled),''',
        marker='makeGmMenuItem("gm-mode-intake"',
    )
    _replace_once(
        app_menu,
        '''        makeMenuItem("file-convert-to-score"),
        makeMenuItem("file-export"),''',
        '''        makeGmMenuItem("gm-quick-pdf", QStringLiteral("一键导出 PDF"), QStringLiteral("Quick Export PDF")),
        makeGmMenuItem("gm-repair-xml", QStringLiteral("容错修复并打开残缺 MusicXML…"), QStringLiteral("Repair & Open Malformed MusicXML…")),
        makeMenuItem("file-export"),''',
        marker='makeGmMenuItem("gm-quick-pdf"',
    )
    # View menu: add native Concert Pitch toggle, Two-Page Fit, Studio Panel toggle & Scan Compare right at top
    app_menu_txt = app_menu.read_text(encoding="utf-8")
    old_view_scan = '        makeGmMenuItem("gm-toggle-scan", QStringLiteral("原稿高清对照"), QStringLiteral("Side-by-Side Scan Compare")),'
    new_view_scan = (
        '        makeGmMenuItem("gm-toggle-studio-panel", QStringLiteral("显示 / 隐藏右侧工具栏"), QStringLiteral("Toggle Studio Panel")),\n'
        '        makeGmMenuItem("gm-zoom-two-pages", QStringLiteral("适应双页显示"), QStringLiteral("Fit Two Pages")),\n'
        '        makeGmMenuItem("gm-toggle-scan", QStringLiteral("原稿高清对照"), QStringLiteral("Side-by-Side Scan Compare")),'
    )
    if old_view_scan in app_menu_txt and 'makeGmMenuItem("gm-toggle-studio-panel"' not in app_menu_txt:
        app_menu.write_text(app_menu_txt.replace(old_view_scan, new_view_scan, 1), encoding="utf-8", newline="\n")
        print("  [OK]   upgraded appmenumodel.cpp View menu with Studio Panel & Fit Two Pages")
    _replace_once(
        app_menu,
        '''    MenuItemList viewItems {
#ifndef Q_OS_MAC
        makeMenuItem("fullscreen"),
#endif''',
        '''    MenuItemList viewItems {
        makeMenuItem("concert-pitch"),
        makeGmMenuItem("gm-toggle-studio-panel", QStringLiteral("显示 / 隐藏右侧工具栏"), QStringLiteral("Toggle Studio Panel")),
        makeGmMenuItem("gm-zoom-two-pages", QStringLiteral("适应双页显示"), QStringLiteral("Fit Two Pages")),
        makeGmMenuItem("gm-toggle-scan", QStringLiteral("原稿高清对照"), QStringLiteral("Side-by-Side Scan Compare")),
        makeSeparator(),
#ifndef Q_OS_MAC
        makeMenuItem("fullscreen"),
#endif''',
        marker='makeGmMenuItem("gm-toggle-studio-panel"',
    )
    # Tools menu: place Graceful Melody orchestral librarian operations at top & fold Plugins at bottom
    _replace_once(
        app_menu,
        '''    MenuItemList toolsItems {
        makeMenuItem("transpose"),''',
        '''    MenuItemList toolsItems {
        makeGmMenuItem("gm-mode-edit", QStringLiteral("电子谱精修（转谱号 / 移调）"), QStringLiteral("Electronic Score Edit (Clef & Transpose)")),
        makeGmMenuItem("gm-mode-split", QStringLiteral("交响分谱拆合"), QStringLiteral("Orchestral Split & Merge")),
        makeGmMenuItem("gm-cue-generate", QStringLiteral("一键生成长休止提示音 (Cue Notes)"), QStringLiteral("Generate Orchestral Cue Notes")),
        makeGmMenuItem("gm-cue-strip", QStringLiteral("清除全部提示音"), QStringLiteral("Strip All Cue Notes")),
        makeGmMenuItem("gm-mode-jianpu", QStringLiteral("五线谱 ↔ 简谱对照"), QStringLiteral("Staff ↔ Jianpu Converter")),
        makeGmMenuItem("gm-mode-symbols", QStringLiteral("多国交响乐理符号库"), QStringLiteral("Orchestral Markings Library")),
        makeGmMenuItem("gm-rust-validate", QStringLiteral("Rust 乐理实时校验"), QStringLiteral("Rust Theory Validator")),
        makeGmMenuItem("gm-open-extensions", QStringLiteral("模型与扩展中心…"), QStringLiteral("Model & Extension Center…")),
        makeSeparator(),
        makeMenuItem("transpose"),''',
        marker='makeGmMenuItem("gm-mode-edit"',
    )
    _replace_once(
        app_menu,
        '''        makeMenuItem("copy-lyrics-to-clipboard"),
        makeMenuItem("del-empty-measures"),
    };

    return makeMenu(TranslatableString("appshell/menu/tools", "&Tools"), toolsItems, "menu-tools");''',
        '''        makeMenuItem("copy-lyrics-to-clipboard"),
        makeMenuItem("del-empty-measures"),
        makeSeparator(),
        makePluginsMenu(),
    };

    return makeMenu(TranslatableString("appshell/menu/tools", "&Tools"), toolsItems, "menu-tools");''',
        marker="makePluginsMenu(),\n    };\n\n    return makeMenu(TranslatableString(\"appshell/menu/tools\"",
    )

    # 6i. ConvertFileToScoreService: disable unsolicited musescore.com/upload-config.json prefetch on startup
    patch_disable_convert_config_prefetch()


def patch_disable_convert_config_prefetch() -> None:
    convert_svc = MS_ROOT / "src" / "project" / "internal" / "convertfiletoscoreservice.cpp"
    _replace_once(
        convert_svc,
        '''    //! NOTE: prefetch and cache convert config
    museScoreComService()->convert()->fetchConfig().onResolve(this, [this](const RetVal<ConvertConfig>& config) {
        if (!config.ret) {
            LOGE() << "Could not prefetch convert config: " << config.ret.toString();
        } else {
            m_config = config.val;
        }
    });''',
        '''    // Graceful Melody: offline-first — do not prefetch musescore.com/upload-config.json on startup
    // (fallback m_config defaults above remain active).''',
        marker="do not prefetch musescore.com/upload-config.json on startup",
    )


def patch_appshell_ui_and_cmake() -> None:
    # 1. Windows Main.qml: Unified Header (GracefulMelodyTitleBar) + Far-Left 68px Workflow Rail
    #    + WindowContent + Full-Window Centered About & Extensions Modals!
    win_main = MS_ROOT / "src" / "appshell" / "qml" / "MuseScore" / "AppShell" / "platform" / "win" / "Main.qml"
    _replace_once(
        win_main,
        "import MuseScore.AppShell",
        'import MuseScore.AppShell\nimport "../../GracefulMelody"',
        marker="../../GracefulMelody",
    )
    _replace_once(
        win_main,
        "    AppTitleBar {\n        id: appTitleBar",
        "    GracefulMelodyTitleBar {\n        id: appTitleBar",
        marker="    GracefulMelodyTitleBar {\n        id: appTitleBar",
    )
    _replace_once(
        win_main,
        '''        height: 32
        title: root.title''',
        '''        height: appTitleBar.implicitHeight
        z: 20
        title: root.title''',
        marker="height: appTitleBar.implicitHeight",
    )
    _replace_once(
        win_main,
        '''    WindowContent {
        id: window

        anchors.top: appTitleBar.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
    }''',
        '''    GracefulMelodyLeftRail {
        id: leftRail

        anchors.top: appTitleBar.bottom
        anchors.left: parent.left
        anchors.bottom: parent.bottom
        z: 10
    }

    WindowContent {
        id: window

        anchors.top: appTitleBar.bottom
        anchors.left: leftRail.right
        anchors.right: parent.right
        anchors.bottom: parent.bottom
    }

    GracefulMelodyExtensionsModal {
        anchors.fill: parent
        z: 9998
    }

    GracefulMelodyAboutModal {
        anchors.fill: parent
        z: 9999
    }''',
        marker="GracefulMelodyLeftRail",
    )

    # 1b. macOS Main.qml & PlatformMenuBar.qml: STRICT 1:1 visual, layout, and menu parity with Windows!
    mac_main = MS_ROOT / "src" / "appshell" / "qml" / "MuseScore" / "AppShell" / "platform" / "mac" / "Main.qml"
    if mac_main.is_file():
        _replace_once(
            mac_main,
            "import MuseScore.AppShell",
            'import MuseScore.AppShell\nimport "../../GracefulMelody"',
            marker="../../GracefulMelody",
        )
        _replace_once(
            mac_main,
            '''    WindowContent {
        id: window

        anchors.fill: parent
    }''',
            '''    GracefulMelodyTitleBar {
        id: appTitleBar

        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right

        height: appTitleBar.implicitHeight
        z: 20
        title: root.title
        windowVisibility: root.visibility
        appWindow: root
    }

    GracefulMelodyLeftRail {
        id: leftRail

        anchors.top: appTitleBar.bottom
        anchors.left: parent.left
        anchors.bottom: parent.bottom
        z: 10
    }

    WindowContent {
        id: window

        anchors.top: appTitleBar.bottom
        anchors.left: leftRail.right
        anchors.right: parent.right
        anchors.bottom: parent.bottom
    }

    GracefulMelodyExtensionsModal {
        anchors.fill: parent
        z: 9998
    }

    GracefulMelodyAboutModal {
        anchors.fill: parent
        z: 9999
    }''',
            marker="GracefulMelodyLeftRail",
        )

    plat_menu = MS_ROOT / "src" / "appshell" / "qml" / "MuseScore" / "AppShell" / "platform" / "PlatformMenuBar.qml"
    if plat_menu.is_file():
        _replace_once(
            plat_menu,
            '''    PlatformAppMenuModel {
        id: menuModel
    }''',
            '''    PlatformAppMenuModel {
        id: menuModel
    }

    GracefulMelodyController {
        id: gmPlatformMenu
        Component.onCompleted: gmPlatformMenu.init()
    }''',
            marker="id: gmPlatformMenu",
        )
        _replace_once(
            plat_menu,
            '''        menuModel.itemsChanged.connect(function() {
            for (var i in menuModel.items) {
                var menu = menuBar.menus[i]
                menu.subitems = menuModel.items[i].subitems
                menu.load()
            }
        })''',
            '''        menuModel.itemsChanged.connect(function() {
            for (var i in menuModel.items) {
                var item = menuModel.items[i]
                var menu = menuBar.menus[i]
                if (!menu || !item) continue
                root.setUpMenu(menu, item)
                menu.load()
            }
        })''',
            marker="root.setUpMenu(menu, item)\n                menu.load()",
        )
        # Upgrade already-patched PlatformMenuBar.qml to destroy subMenu objects cleanly instead of C++-owned menuItem()
        pm_txt = plat_menu.read_text(encoding="utf-8")
        old_pm_load = '''                var prevItems = []
                for (var p = 0; p < items.length; ++p) {
                    if (items[p]) prevItems.push(items[p])
                }
                clear()
                for (var d = 0; d < prevItems.length; ++d) {
                    if (prevItems[d] && typeof prevItems[d].destroy === "function") prevItems[d].destroy()
                }'''
        new_pm_load = '''                var prevTargets = []
                for (var p = 0; p < items.length; ++p) {
                    var entry = items[p]
                    if (!entry) continue
                    prevTargets.push(entry.subMenu ? entry.subMenu : entry)
                }
                clear()
                for (var d = 0; d < prevTargets.length; ++d) {
                    if (prevTargets[d] && typeof prevTargets[d].destroy === "function") prevTargets[d].destroy()
                }'''
        if old_pm_load in pm_txt:
            plat_menu.write_text(pm_txt.replace(old_pm_load, new_pm_load, 1), encoding="utf-8", newline="\n")
            print("  [OK]   upgraded PlatformMenuBar.qml submenu destroy targets")
        _replace_once(
            plat_menu,
            '''            function load() {
                clear()''',
            '''            function load() {
''' + new_pm_load,
            marker="var prevTargets = []",
        )
        _replace_once(
            plat_menu,
            '''            onTriggered: {
                Qt.callLater(menuModel.handleMenuItem, id)
            }''',
            '''            onTriggered: {
                if (String(id).indexOf("gm-") === 0) {
                    gmPlatformMenu.handleStudioMenuAction(String(id))
                } else {
                    Qt.callLater(menuModel.handleMenuItem, id)
                }
            }''',
            marker='gmPlatformMenu.handleStudioMenuAction',
        )

    # 2. WindowContent.qml: Remove MuseScore's "主页 | 乐谱 | 发布" top tab bar completely (toolBars: [])!
    wc_qml = MS_ROOT / "src" / "appshell" / "qml" / "MuseScore" / "AppShell" / "WindowContent.qml"
    _replace_once(
        wc_qml,
        '''    toolBars: [
        DockToolBar {
            id: mainToolBar

            objectName: "mainToolBar"
            title: qsTrc("appshell", "Main toolbar")

            floatable: false
            closable: false

            navigationSection: topToolbarKeyNavSec

            MainToolBar {
                id: toolBar
                navigation.section: mainToolBar.navigationSection
                navigation.order: 1

                currentUri: root.currentPageUri

                navigation.onActiveChanged: {
                    if (navigation.active) {
                        mainToolBar.forceActiveFocus()
                    }
                }

                onSelected: function(uri) {
                    api.launcher.open(uri)
                }

                Component.onCompleted: {
                    toolBar.focusOnFirst()
                }
            }
        }
    ]''',
        '''    // Graceful Melody v0.3.0: Unified 丝竹雅韵 top bar replaces MuseScore Home/Score/Publish tabs
    toolBars: []''',
        marker="Unified 丝竹雅韵 top bar replaces MuseScore",
    )

    # 3. NotationPage.qml:
    #    - objectName: "NotationV3" (fresh clean layout even when upgrading from v0.2.0!)
    #    - verticalPanelDefaultWidth: 256 (sleek collapsible drawer)
    #    - mainToolBars: [] (our 46px Charcoal Top Bar owns all primary actions)
    #    - palettesPanel / layoutPanel / inspectorPanel default visible: false (1-click toggle via top bar!)
    #    - central: GracefulMelodyCentralHost (OMR Scan Compare SplitView | 60fps NotationView | 388px Right Studio Panel)
    np_qml = MS_ROOT / "src" / "appshell" / "qml" / "MuseScore" / "AppShell" / "NotationPage" / "NotationPage.qml"
    _replace_once(
        np_qml,
        "import MuseScore.Playback",
        'import MuseScore.Playback\nimport "../GracefulMelody"',
        marker="../GracefulMelody",
    )
    _replace_once(
        np_qml,
        '    objectName: "Notation"',
        '    objectName: "NotationV3"',
        marker='objectName: "NotationV3"',
    )
    _replace_once(
        np_qml,
        "    readonly property int verticalPanelDefaultWidth: 300",
        "    readonly property int verticalPanelDefaultWidth: 256",
        marker="verticalPanelDefaultWidth: 256",
    )

    # Remove redundant MS4 mainToolBars cleanly by replacing the entire mainToolBars block
    np_text = np_qml.read_text(encoding="utf-8")
    if "// Graceful Melody v0.3.0: mainToolBars unified into Charcoal Header" not in np_text:
        start_idx = np_text.index("    mainToolBars: [")
        end_idx = np_text.index("\n    toolBars: [", start_idx)
        np_text = (
            np_text[:start_idx]
            + "    // Graceful Melody v0.3.0: mainToolBars unified into Charcoal Header\n    mainToolBars: []\n"
            + np_text[end_idx:]
        )
        np_qml.write_text(np_text, encoding="utf-8", newline="\n")
        print("  [OK]   patched: NotationPage.qml (mainToolBars: [])")
    else:
        print("  [SKIP] already patched: NotationPage.qml (mainToolBars)")

    # Collapse Palettes / Layout / Properties by default (1-click toggleable from top bar "符号面板")
    for panel_id in ("palettesPanel", "layoutPanel", "inspectorPanel"):
        _replace_once(
            np_qml,
            f'''            id: {panel_id}

            objectName:''',
            f'''            id: {panel_id}
            visible: false

            objectName:''',
            marker=f"            id: {panel_id}\n            visible: false",
        )

    # Replace central NotationView with GracefulMelodyCentralHost
    _replace_once(
        np_qml,
        '''    central: NotationView {
        id: notationView
        name: "MainNotationView"

        isNavigatorVisible: root.pageModel.isNavigatorVisible
        isBraillePanelVisible: root.pageModel.isBraillePanelVisible
        isMainView: true

        Component.onCompleted: {
            root.notationView = notationView.paintView

            root.setDefaultNavigationControl(notationView.defaultNavigationControl)
        }

        Component.onDestruction: {
            root.setDefaultNavigationControl(null)
        }
    }''',
        '''    central: GracefulMelodyCentralHost {
        id: notationView

        isNavigatorVisible: root.pageModel.isNavigatorVisible
        isBraillePanelVisible: root.pageModel.isBraillePanelVisible

        Component.onCompleted: {
            root.notationView = notationView.paintView

            root.setDefaultNavigationControl(notationView.defaultNavigationControl)
        }

        Component.onDestruction: {
            root.setDefaultNavigationControl(null)
        }
    }''',
        marker="central: GracefulMelodyCentralHost",
    )

    # 4. Polish UndoHistoryPanel selected row contrast (crisp white text & checkmark on burgundy!)
    uh_qml = MS_ROOT / "src" / "notationscene" / "qml" / "MuseScore" / "NotationScene" / "UndoHistoryPanel.qml"
    _replace_once(
        uh_qml,
        '''                        iconCode: IconCode.TICK_RIGHT_ANGLE
                        visible: listItem.ListView.isCurrentItem''',
        '''                        iconCode: IconCode.TICK_RIGHT_ANGLE
                        visible: listItem.ListView.isCurrentItem
                        color: "#FFFFFF"''',
        marker='iconCode: IconCode.TICK_RIGHT_ANGLE\n                        visible: listItem.ListView.isCurrentItem\n                        color: "#FFFFFF"',
    )
    _replace_once(
        uh_qml,
        '''                    text: listItem.text
                    font: {''',
        '''                    text: listItem.text
                    color: listItem.ListView.isCurrentItem ? "#FFFFFF" : ui.theme.fontPrimaryColor
                    font: {''',
        marker='color: listItem.ListView.isCurrentItem ? "#FFFFFF" : ui.theme.fontPrimaryColor',
    )

    # 4b. Style AppMenuBar for Option A Vienna Urtext Light + Dark unified plain typography & gm-* router!
    amb_qml = MS_ROOT / "src" / "appshell" / "qml" / "MuseScore" / "AppShell" / "platform" / "AppMenuBar.qml"
    amb_text = amb_qml.read_text(encoding="utf-8")
    unified_btn_style = '''        readonly property bool darkBar: gmMenu.isDarkMode

        contentItem: Text {
            id: textLabel

            text: appMenuModel.isNavigationStarted ? radioButtonDelegate.titleWithMnemonicUnderline : radioButtonDelegate.title
            textFormat: Text.RichText
            font.family: gmMenu.uiFontFamily
            font.pixelSize: 13
            color: {
                if (radioButtonDelegate.isMenuOpened) return "#FFFFFF"
                if (radioButtonDelegate.darkBar) return (radioButtonDelegate.mouseArea.containsMouse || radioButtonDelegate.highlight) ? "#FFFFFF" : "#D6DCE6"
                return (radioButtonDelegate.mouseArea.containsMouse || radioButtonDelegate.highlight) ? "#1C1917" : "#3A3530"
            }
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }

        backgroundItem: Rectangle {
            radius: 6
            color: {
                if (radioButtonDelegate.isMenuOpened) return radioButtonDelegate.darkBar ? "#C44557" : "#9E2A3B"
                if (radioButtonDelegate.mouseArea.containsMouse || radioButtonDelegate.highlight)
                    return radioButtonDelegate.darkBar ? "#323844" : "#EAE4D8"
                return "transparent"
            }
            Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }
        }'''
    legacy_hero_style = '''        readonly property bool isHeroMenu: radioButtonDelegate.menuId === "menu-graceful"
        readonly property bool darkBar: gmMenu.isDarkMode

        contentItem: Text {
            id: textLabel

            text: (appMenuModel.isNavigationStarted ? radioButtonDelegate.titleWithMnemonicUnderline : radioButtonDelegate.title)
                  + (radioButtonDelegate.isHeroMenu ? " ▾" : "")
            textFormat: Text.RichText
            font.family: "Microsoft YaHei UI"
            font.pixelSize: 13
            font.bold: radioButtonDelegate.isHeroMenu
            color: {
                if (radioButtonDelegate.isMenuOpened) return "#FFFFFF"
                if (radioButtonDelegate.isHeroMenu) return radioButtonDelegate.darkBar ? "#F5A3AE" : "#9E2A3B"
                if (radioButtonDelegate.darkBar) return (radioButtonDelegate.mouseArea.containsMouse || radioButtonDelegate.highlight) ? "#FFFFFF" : "#D6DCE6"
                return (radioButtonDelegate.mouseArea.containsMouse || radioButtonDelegate.highlight) ? "#1C1917" : "#3A3530"
            }
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }

        backgroundItem: Rectangle {
            radius: 6
            border.width: radioButtonDelegate.isHeroMenu && !radioButtonDelegate.isMenuOpened ? 1 : 0
            border.color: radioButtonDelegate.darkBar ? "#693842" : "#E8C9CE"
            color: {
                if (radioButtonDelegate.isMenuOpened) return radioButtonDelegate.darkBar ? "#C44557" : "#9E2A3B"
                if (radioButtonDelegate.isHeroMenu) {
                    if (radioButtonDelegate.mouseArea.containsMouse || radioButtonDelegate.highlight)
                        return radioButtonDelegate.darkBar ? "#4D2B34" : "#EED7DB"
                    return radioButtonDelegate.darkBar ? "#3B2229" : "#F6E6E8"
                }
                if (radioButtonDelegate.mouseArea.containsMouse || radioButtonDelegate.highlight)
                    return radioButtonDelegate.darkBar ? "#323844" : "#EAE4D8"
                return "transparent"
            }
            Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }
        }'''
    if legacy_hero_style in amb_text:
        amb_text = amb_text.replace(legacy_hero_style, unified_btn_style, 1)
        amb_qml.write_text(amb_text, encoding="utf-8", newline="\n")
        print("  [OK]   upgraded AppMenuBar.qml (unified plain typography, removed hero pill)")
    elif "GracefulMelodyController {\n        id: gmMenu" not in amb_text:
        if "root.mapToItem(null, 0, 0)" not in amb_text:
            amb_text = amb_text.replace(
                "        appMenuAreaRect: Qt.rect(root.x, root.y, root.width, root.height)",
                "        appMenuAreaRect: {\n            var p = root.mapToItem(null, 0, 0)\n            return Qt.rect(p.x, p.y, root.width, root.height)\n        }",
                1,
            )
        amb_text = amb_text.replace(
            "        buttonType: FlatButton.TextOnly\n        isNarrow: true\n        margins: 8",
            "        buttonType: FlatButton.TextOnly\n        isNarrow: true\n        height: 30\n        margins: 7",
            1,
        )
        amb_text = amb_text.replace(
            "    Component.onCompleted: {\n        appMenuModel.load()\n    }",
            "    GracefulMelodyController {\n        id: gmMenu\n        Component.onCompleted: gmMenu.init()\n    }\n\n    Component.onCompleted: {\n        appMenuModel.load()\n    }",
            1,
        )
        fresh_upstream_style = '''        contentItem: StyledTextLabel {
            id: textLabel

            text: appMenuModel.isNavigationStarted ? radioButtonDelegate.titleWithMnemonicUnderline : radioButtonDelegate.title
            textFormat: Text.RichText
            font: ui.theme.defaultFont
        }

        backgroundItem: AppButtonBackground {
            mouseArea: radioButtonDelegate.mouseArea

            highlight: radioButtonDelegate.highlight

            color: radioButtonDelegate.normalColor
        }'''
        old_btn_style = '''        contentItem: Text {
            id: textLabel

            text: appMenuModel.isNavigationStarted ? radioButtonDelegate.titleWithMnemonicUnderline : radioButtonDelegate.title
            textFormat: Text.RichText
            font.family: gmMenu.uiFontFamily
            font.pixelSize: 13
            color: (radioButtonDelegate.isMenuOpened || radioButtonDelegate.mouseArea.containsMouse || radioButtonDelegate.highlight)
                   ? "#FFFFFF"
                   : "#DCE2EC"
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }

        backgroundItem: Rectangle {
            radius: 5
            color: radioButtonDelegate.isMenuOpened
                   ? "#A62C3D"
                   : ((radioButtonDelegate.mouseArea.containsMouse || radioButtonDelegate.highlight) ? "#353C48" : "transparent")
        }'''
        if fresh_upstream_style in amb_text:
            amb_text = amb_text.replace(fresh_upstream_style, unified_btn_style, 1)
        elif old_btn_style in amb_text:
            amb_text = amb_text.replace(old_btn_style, unified_btn_style, 1)
        else:
            raise RuntimeError("AppMenuBar.qml contentItem/backgroundItem anchor not found")

        amb_text = amb_text.replace(
            "        onHandleMenuItem: function(itemId) {\n            Qt.callLater(appMenuModel.handleMenuItem, itemId)\n        }",
            "        onHandleMenuItem: function(itemId) {\n            if (String(itemId).indexOf(\"gm-\") === 0) {\n                appMenuModel.handleMenuItem(itemId)\n                gmMenu.handleStudioMenuAction(String(itemId))\n            } else {\n                Qt.callLater(appMenuModel.handleMenuItem, itemId)\n            }\n        }",
            1,
        )
        amb_qml.write_text(amb_text, encoding="utf-8", newline="\n")
        print("  [OK]   patched: AppMenuBar.qml (Option A unified typography + gm-* router)")
    else:
        print("  [SKIP] already patched: AppMenuBar.qml (Option A unified)")

    # Upgrade already-patched AppMenuBar.qml so gm-* menu clicks also reset Alt/keyboard menu navigation!
    amb_nav_txt = amb_qml.read_text(encoding="utf-8")
    old_gm_route = "            if (String(itemId).indexOf(\"gm-\") === 0) {\n                gmMenu.handleStudioMenuAction(String(itemId))"
    new_gm_route = "            if (String(itemId).indexOf(\"gm-\") === 0) {\n                appMenuModel.handleMenuItem(itemId)\n                gmMenu.handleStudioMenuAction(String(itemId))"
    if old_gm_route in amb_nav_txt:
        amb_qml.write_text(amb_nav_txt.replace(old_gm_route, new_gm_route, 1), encoding="utf-8", newline="\n")
        print("  [OK]   upgraded AppMenuBar.qml gm-* handler to reset Alt menu navigation")

    # Upgrade already-patched AppMenuBar.qml hardcoded font to cross-platform gmMenu.uiFontFamily
    amb_font_txt = amb_qml.read_text(encoding="utf-8")
    if 'font.family: "Microsoft YaHei UI"' in amb_font_txt:
        amb_qml.write_text(
            amb_font_txt.replace('font.family: "Microsoft YaHei UI"', "font.family: gmMenu.uiFontFamily"),
            encoding="utf-8",
            newline="\n",
        )
        print("  [OK]   upgraded AppMenuBar.qml to cross-platform gmMenu.uiFontFamily")

    # 5. Wire C++/QML/Resources + Qt6::Network/Widgets + engraving/notation/project libs in appshell_qml CMakeLists.txt
    qml_cmake = MS_ROOT / "src" / "appshell" / "qml" / "MuseScore" / "AppShell" / "CMakeLists.txt"
    gm_cpp_block = (
        "        GracefulMelody/gracefulmelodycontroller.cpp\n"
        "        GracefulMelody/gracefulmelodycontroller.h\n"
        "        GracefulMelody/gracefulmelodycontroller_internal.h\n"
        "        GracefulMelody/gracefulmelodycontroller_librarian.cpp\n"
        "        GracefulMelody/gracefulmelodycontroller_services.cpp\n"
        "        GracefulMelody/gracefulmelodycontroller_selftest.cpp"
    )
    gm_qml_block = (
        "        GracefulMelody/GracefulMelodyCentralHost.qml\n"
        "        GracefulMelody/GracefulMelodyStudioCheckBox.qml\n"
        "        GracefulMelody/GracefulMelodyStudioPartCombo.qml\n"
        "        GracefulMelody/GracefulMelodyOmrComparePane.qml\n"
        "        GracefulMelody/GracefulMelodyMode0RefinePanel.qml\n"
        "        GracefulMelody/GracefulMelodyMode1ImportPanel.qml\n"
        "        GracefulMelody/GracefulMelodyMode2LibrarianPanel.qml\n"
        "        GracefulMelody/GracefulMelodyMode3JianpuPanel.qml\n"
        "        GracefulMelody/GracefulMelodyMode4SymbolPanel.qml\n"
        "        GracefulMelody/GracefulMelodyOverlays.qml\n"
        "        GracefulMelody/GracefulMelodyLeftRail.qml\n"
        "        GracefulMelody/GracefulMelodyAboutModal.qml\n"
        "        GracefulMelody/GracefulMelodyExtensionsModal.qml\n"
        "        GracefulMelody/GracefulMelodyTitleBar.qml"
    )
    cmake_cur = qml_cmake.read_text(encoding="utf-8")
    if "gracefulmelodycontroller_librarian.cpp" not in cmake_cur:
        legacy_cpp = (
            "        GracefulMelody/gracefulmelodycontroller.cpp\n"
            "        GracefulMelody/gracefulmelodycontroller.h"
        )
        if legacy_cpp in cmake_cur:
            _replace_once(qml_cmake, legacy_cpp, gm_cpp_block, marker="gracefulmelodycontroller_librarian.cpp")
        else:
            _replace_once(
                qml_cmake,
                "        welcomedialogmodel.cpp\n        welcomedialogmodel.h",
                "        welcomedialogmodel.cpp\n        welcomedialogmodel.h\n" + gm_cpp_block,
                marker="gracefulmelodycontroller_librarian.cpp",
            )
    cmake_cur = qml_cmake.read_text(encoding="utf-8")
    if "GracefulMelodyMode2LibrarianPanel.qml" not in cmake_cur:
        legacy_qml = (
            "        GracefulMelody/GracefulMelodyCentralHost.qml\n"
            "        GracefulMelody/GracefulMelodyLeftRail.qml\n"
            "        GracefulMelody/GracefulMelodyAboutModal.qml\n"
            "        GracefulMelody/GracefulMelodyExtensionsModal.qml"
        )
        if legacy_qml in cmake_cur:
            _replace_once(qml_cmake, legacy_qml, gm_qml_block, marker="GracefulMelodyMode2LibrarianPanel.qml")
        else:
            _replace_once(
                qml_cmake,
                "        WindowContent.qml",
                "        WindowContent.qml\n" + gm_qml_block,
                marker="GracefulMelodyMode2LibrarianPanel.qml",
            )
    cmake_cur = qml_cmake.read_text(encoding="utf-8")
    if "GracefulMelody/GracefulMelodyTitleBar.qml" not in cmake_cur:
        _replace_once(
            qml_cmake,
            "        GracefulMelody/GracefulMelodyExtensionsModal.qml",
            "        GracefulMelody/GracefulMelodyExtensionsModal.qml\n        GracefulMelody/GracefulMelodyTitleBar.qml",
            marker="GracefulMelody/GracefulMelodyTitleBar.qml",
        )
    _replace_once(
        qml_cmake,
        '''qt_add_resources(appshell_qml appshell_qml_resources
    PREFIX
        /
    FILES
        resources/OnlineSoundsPreview.gif
)''',
        '''qt_add_resources(appshell_qml appshell_qml_resources
    PREFIX
        /
    FILES
        resources/OnlineSoundsPreview.gif
        GracefulMelody/app_logo.png
)

find_package(Qt6 REQUIRED COMPONENTS Network Widgets)
target_link_libraries(appshell_qml PRIVATE Qt6::Network Qt6::Widgets engraving notation project muse::audio)''',
        marker="GracefulMelody/app_logo.png",
    )
    # Ensure muse::audio is linked even on already-patched trees (required for IAudioConfiguration SoundFont registration)
    qml_cmake_txt = qml_cmake.read_text(encoding="utf-8")
    old_link = "target_link_libraries(appshell_qml PRIVATE Qt6::Network Qt6::Widgets engraving notation project)"
    new_link = "target_link_libraries(appshell_qml PRIVATE Qt6::Network Qt6::Widgets engraving notation project muse::audio)"
    if old_link in qml_cmake_txt:
        qml_cmake.write_text(qml_cmake_txt.replace(old_link, new_link), encoding="utf-8", newline="\n")
        print("  [OK]   added muse::audio linkage to appshell_qml/CMakeLists.txt")
    _replace_once(
        qml_cmake,
        '''target_include_directories(appshell_qml PRIVATE
    DevTools/Settings
    FirstLaunchSetup
    PublishPage
)''',
        '''target_include_directories(appshell_qml PRIVATE
    DevTools/Settings
    FirstLaunchSetup
    PublishPage
    GracefulMelody
)''',
        marker="    GracefulMelody\n)",
    )


def patch_tuplet_breaths() -> None:
    """Place a breath after the performed duration, once the tuplet has been attached."""
    base = MS_ROOT / "src/importexport/musicxml/internal/import"
    source = base / "importmusicxmlpass2.cpp"
    header = base / "importmusicxmlpass2.h"
    marker = "    MusicXmlTupletDesc tupletDesc() const { return m_tupletDesc; }"
    _replace_once(header, marker, "    void addBreaths(engraving::ChordRest* cr) const;\n" + marker)
    _replace_once(
        source,
        'cr->measure()->getSegment(SegmentType::Breath, cr->tick() + cr->ticks())',
        'cr->measure()->getSegment(SegmentType::Breath, cr->tick() + cr->actualTicks())',
    )
    _replace_once(
        source,
        '            addBreath(notation, cr);',
        '            // Deferred until the tuplet is attached in addBreaths().',
    )
    marker = "void MusicXmlParserNotations::addNotation(const Notation& notation, ChordRest* const cr, Note* const note)"
    _replace_once(
        source,
        marker,
        """void MusicXmlParserNotations::addBreaths(ChordRest* cr) const
{
    for (const Notation& notation : m_notations) {
        if (notation.name() == u"breath" && notation.symId() != SymId::noSym) {
            addBreath(notation, cr);
        }
    }
}

""" + marker,
    )
    anchor = "    // Add all lyrics from grace notes attached to this chord"
    _replace_once(
        source,
        anchor,
        """    // Written durations can overrun the barline until the tuplet ratio is known.
    if (cr) {
        notations.addBreaths(cr);
    }

""" + anchor,
    )


def patch_file_drag_handling() -> None:
    """Validate URL drops in the main window before native handlers take the first file."""
    path = MS_ROOT / "src/appshell/internal/applicationactioncontroller.cpp"
    _replace_once(path, "#include <QFileOpenEvent>", "#include <QFileOpenEvent>\n#include <QFileInfo>")
    anchor = "    if (watched == qWindow()) {\n        if (event->type() == QEvent::DragEnter) {"
    _replace_once(path, anchor, """    if (watched == qWindow()) {
        if (event->type() == QEvent::DragEnter || event->type() == QEvent::DragMove || event->type() == QEvent::Drop) {
            auto* drop = static_cast<QDropEvent*>(event);
            const auto urls = drop->mimeData()->urls();
            if (!urls.isEmpty() && (urls.size() != 1 || !urls.first().isLocalFile()
                                    || !QFileInfo(urls.first().toLocalFile()).isFile())) {
                drop->ignore();
                return true;
            }
        }
        if (event->type() == QEvent::DragEnter) {""", marker="auto* drop = static_cast<QDropEvent*>(event);")
    anchor = """            if (!urls.isEmpty() && (urls.size() != 1 || !urls.first().isLocalFile()
                                    || !QFileInfo(urls.first().toLocalFile()).isFile())) {
                drop->ignore();
                return true;
            }"""
    _replace_once(path, anchor, anchor + """
            if (!urls.isEmpty()) {
                const QFileInfo info(urls.first().toLocalFile());
                static const QStringList scans { "pdf", "png", "jpg", "jpeg", "tif", "tiff", "bmp", "webp" };
                if (qApp->property("gmBlockFileDrop").toBool() || !info.isReadable()
                    || !drop->possibleActions().testFlag(Qt::CopyAction)
                    || (!scans.contains(info.suffix().toLower()) && dragTarget(urls.first()) == DragTarget::Unknown)) {
                    drop->ignore();
                    return true;
                }
            }""")
    _replace_once(path,
                  "            event->setDropAction(Qt::LinkAction);\n            event->acceptProposedAction();",
                  """            if (!event->possibleActions().testFlag(Qt::CopyAction)) {
                event->ignore();
                return true;
            }
            event->setDropAction(Qt::CopyAction);
            event->accept();""")
    _replace_once(path,
                  "        if (shouldBeHandled) {\n            event->accept();",
                  "        if (shouldBeHandled) {\n            event->setDropAction(Qt::CopyAction);\n            event->accept();")


def patch_global_undo_redo_hooks() -> None:
    """B12-R4-01: Route global action://undo & action://redo through unified studio handler before native dispatch."""
    h_path = MS_ROOT / "src/appshell/internal/applicationactioncontroller.h"
    cpp_path = MS_ROOT / "src/appshell/internal/applicationactioncontroller.cpp"
    _replace_once(
        h_path,
        """    void preInit();
    void init();""",
        """    void preInit();
    void init();

    using GlobalUndoRedoHandler = bool(*)();
    static void setGlobalUndoRedoHandlers(GlobalUndoRedoHandler onUndo, GlobalUndoRedoHandler onRedo);""",
        marker="setGlobalUndoRedoHandlers",
    )
    _replace_once(
        cpp_path,
        """void ApplicationActionController::doGlobalUndo()
{
    if (hasProjectAndIsFocused()) {
        dispatcher()->dispatch("action://notation/undo");
    } else {
        // resolve other actions
    }
}

void ApplicationActionController::doGlobalRedo()
{
    if (hasProjectAndIsFocused()) {
        dispatcher()->dispatch("action://notation/redo");
    } else {
        // resolve other actions
    }
}""",
        """static ApplicationActionController::GlobalUndoRedoHandler s_gmOnGlobalUndo = nullptr;
static ApplicationActionController::GlobalUndoRedoHandler s_gmOnGlobalRedo = nullptr;

void ApplicationActionController::setGlobalUndoRedoHandlers(GlobalUndoRedoHandler onUndo, GlobalUndoRedoHandler onRedo)
{
    s_gmOnGlobalUndo = onUndo;
    s_gmOnGlobalRedo = onRedo;
}

void ApplicationActionController::doGlobalUndo()
{
    if (s_gmOnGlobalUndo && s_gmOnGlobalUndo()) {
        return;
    }
    if (hasProjectAndIsFocused()) {
        dispatcher()->dispatch("action://notation/undo");
    } else {
        // resolve other actions
    }
}

void ApplicationActionController::doGlobalRedo()
{
    if (s_gmOnGlobalRedo && s_gmOnGlobalRedo()) {
        return;
    }
    if (hasProjectAndIsFocused()) {
        dispatcher()->dispatch("action://notation/redo");
    } else {
        // resolve other actions
    }
}""",
        marker="s_gmOnGlobalUndo",
    )


def patch_musicxml_direction_timing() -> None:
    """Retain the beat of a tempo and of annotations between note attacks (including nested & fractional offsets)."""
    base = MS_ROOT / "src/importexport/musicxml/internal"
    source = base / "import/importmusicxmlpass2.cpp"
    header = base / "import/importmusicxmlpass2.h"
    _replace_once(
        header,
        "    engraving::Fraction m_offset;",
        "    engraving::Fraction m_offset;\n    bool m_hasSoundOffset = false;\n    engraving::Fraction m_soundOffset = engraving::Fraction(0, 1);",
        marker="m_hasSoundOffset",
    )
    # B12-R6-04: Parse MusicXML 4.0 XSD xs:decimal <offset> (e.g. 0.5, 1.5, -0.25, 2) rationally instead of readInt()!
    offset_helper = """static engraving::Fraction gmParseMusicXmlOffsetTicks(
    const String& rawText, int divs, MusicXmlParserPass1& pass1, const XmlStreamReader* xmlReader)
{
    const std::string s = rawText.trimmed().toStdString();
    if (s.empty() || divs <= 0) {
        return engraving::Fraction(0, 1);
    }
    try {
        size_t pos = 0;
        const int iv = std::stoi(s, &pos);
        if (pos == s.size()) {
            return pass1.calcTicks(iv, divs, xmlReader);
        }
    } catch (...) {
    }
    int sign = 1;
    size_t idx = 0;
    if (s[0] == '-') {
        sign = -1;
        idx = 1;
    } else if (s[0] == '+') {
        idx = 1;
    }
    const std::string body = s.substr(idx);
    const size_t dot = body.find('.');
    if (dot != std::string::npos && body.find('.', dot + 1) == std::string::npos) {
        std::string ipStr = body.substr(0, dot);
        std::string fpStr = body.substr(dot + 1);
        while (!fpStr.empty() && fpStr.back() == '0') {
            fpStr.pop_back();
        }
        if (fpStr.empty()) {
            try {
                size_t p0 = 0;
                const int iv0 = ipStr.empty() ? 0 : std::stoi(ipStr, &p0);
                if (ipStr.empty() || p0 == ipStr.size()) {
                    return pass1.calcTicks(sign * iv0, divs, xmlReader);
                }
            } catch (...) {
            }
        } else if (fpStr.size() <= 6) {
            try {
                size_t p1 = 0;
                size_t p2 = 0;
                const long long ip = ipStr.empty() ? 0 : std::stoll(ipStr, &p1);
                const long long fp = std::stoll(fpStr, &p2);
                if ((ipStr.empty() || p1 == ipStr.size()) && p2 == fpStr.size() && ip >= 0 && fp >= 0) {
                    long long scale = 1;
                    for (size_t k = 0; k < fpStr.size(); ++k) {
                        scale *= 10;
                    }
                    const long long num = static_cast<long long>(sign) * (ip * scale + fp);
                    const long long den = scale * 4LL * static_cast<long long>(divs);
                    if (num >= -2147483647LL && num <= 2147483647LL && den > 0 && den <= 2147483647LL) {
                        engraving::Fraction f(static_cast<int>(num), static_cast<int>(den));
                        f.reduce();
                        return f;
                    }
                }
            } catch (...) {
            }
        }
    }
    try {
        size_t pd = 0;
        const double d = std::stod(s, &pd);
        if (pd == s.size() && std::isfinite(d)) {
            const int ticks = static_cast<int>(std::llround(d * engraving::Constants::DIVISION / static_cast<double>(divs)));
            engraving::Fraction f(ticks, 4 * engraving::Constants::DIVISION);
            f.reduce();
            return f;
        }
    } catch (...) {
    }
    return engraving::Fraction(0, 1);
}

"""
    _replace_once(
        source,
        "static bool canAddTempoText(",
        offset_helper + "static bool canAddTempoText(",
        marker="gmParseMusicXmlOffsetTicks(",
    )
    if "return engraving::Fraction::fromTicks(ticks);" in source.read_text(encoding="utf-8"):
        _replace_once(
            source,
            "return engraving::Fraction::fromTicks(ticks);",
            "engraving::Fraction f(ticks, 4 * engraving::Constants::DIVISION);\n            f.reduce();\n            return f;",
        )
    src_txt = source.read_text(encoding="utf-8")
    if "m_soundOffset = m_pass1.calcTicks(m_e.readInt(), m_pass2.divs(), &m_e);" in src_txt:
        _replace_once(
            source,
            "m_soundOffset = m_pass1.calcTicks(m_e.readInt(), m_pass2.divs(), &m_e);",
            "m_soundOffset = gmParseMusicXmlOffsetTicks(m_e.readText(), m_pass2.divs(), m_pass1, &m_e);",
        )
    else:
        _replace_once(
            source,
            """        } else if (m_e.name() == "swing") {
            swing();
        } else {""",
            """        } else if (m_e.name() == "swing") {
            swing();
        } else if (m_e.name() == "offset") {
            m_soundOffset = gmParseMusicXmlOffsetTicks(m_e.readText(), m_pass2.divs(), m_pass1, &m_e);
            m_hasSoundOffset = true;
        } else {""",
            marker="m_hasSoundOffset = true;",
        )
    _replace_once(
        base / "export/exportmusicxml.cpp",
        "                        if (e->track() == st && e->isFiguredBass()) {",
        """                        // Directions can fall between notes, even on an otherwise all-rest staff.
                        if (e->track() == st && e->tick() > m->tick()) {
                            addFraction(e->tick() - m->tick());
                        }
                        if (e->track() == st && e->isFiguredBass()) {""",
    )
    _replace_once(source, "    bool tempoTextAdded = false;",
                  "    bool tempoTextAdded = false;\n    bool offsetAppliesToSound = false;")
    src_txt = source.read_text(encoding="utf-8")
    if "m_offset = m_pass1.calcTicks(m_e.readInt(), m_pass2.divs(), &m_e);" in src_txt:
        if 'offsetAppliesToSound = m_e.attribute("sound") == "yes";' in src_txt:
            _replace_once(
                source,
                "m_offset = m_pass1.calcTicks(m_e.readInt(), m_pass2.divs(), &m_e);",
                "m_offset = gmParseMusicXmlOffsetTicks(m_e.readText(), m_pass2.divs(), m_pass1, &m_e);",
            )
        else:
            _replace_once(
                source,
                "            m_offset = m_pass1.calcTicks(m_e.readInt(), m_pass2.divs(), &m_e);",
                """            offsetAppliesToSound = m_e.attribute("sound") == "yes";
            m_offset = gmParseMusicXmlOffsetTicks(m_e.readText(), m_pass2.divs(), m_pass1, &m_e);""",
            )

    # B12-R5-01: Unify ALL hidden TempoText placement paths (incl. print-object="no" metronome direct & delayed!) to tempoTick!
    _replace_once(
        source,
        """        tt->setVisible(m_visible);

        m_pass2.addElemOffset(tt, m_track, placement(), measure, tick + m_offset);""",
        """        tt->setVisible(m_visible);

        m_pass2.addElemOffset(tt, m_track, placement(), measure, m_visible ? (tick + m_offset) : tempoTick);""",
        marker="m_visible ? (tick + m_offset) : tempoTick",
    )
    _replace_once(
        source,
        """                if (hasTotalY()) {
                    // Add element to score later, after collecting all the others and sorting by default-y
                    // This allows default-y to be at least respected by the order of elements
                    MusicXmlDelayedDirectionElement* delayedDirection = new MusicXmlDelayedDirectionElement(
                        totalY(), t, m_track, placement(), measure, tick + m_offset);
                    delayedDirections.push_back(delayedDirection);
                } else {
                    m_pass2.addElemOffset(t, m_track, placement(), measure, tick + m_offset);
                }""",
        """                const Fraction elemTick = (t->isTempoText() && !m_visible) ? tempoTick : (tick + m_offset);
                if (hasTotalY()) {
                    // Add element to score later, after collecting all the others and sorting by default-y
                    // This allows default-y to be at least respected by the order of elements
                    MusicXmlDelayedDirectionElement* delayedDirection = new MusicXmlDelayedDirectionElement(
                        totalY(), t, m_track, placement(), measure, elemTick);
                    delayedDirections.push_back(delayedDirection);
                } else {
                    m_pass2.addElemOffset(t, m_track, placement(), measure, elemTick);
                }""",
        marker="const Fraction elemTick = (t->isTempoText() && !m_visible) ? tempoTick : (tick + m_offset);",
    )

    text = source.read_text(encoding="utf-8")
    start = text.index("    handleRepeats(measure, tick + m_offset,")
    end = text.index("    if (tempoTextAdded) {", start)
    block = text[start:end]
    new_tempo_decl = (
        "    Fraction tempoTick = m_hasSoundOffset ? (tick + m_soundOffset) : (offsetAppliesToSound ? tick + m_offset : tick);\n"
        "    if (tempoTick < Fraction(0, 1)) {\n"
        "        tempoTick = Fraction(0, 1);\n"
        "    }\n"
    )
    if "Fraction tempoTick = m_hasSoundOffset ?" in text:
        if block.count("tempoTick.ticks()") != 3 or block.count("m_score->setTempo(tempoTick,") != 2:
            raise RuntimeError("Incomplete MusicXML direction patch")
        return
    elif "const Fraction tempoTick = offsetAppliesToSound ? tick + m_offset : tick;" in text:
        _replace_once(
            source,
            "    const Fraction tempoTick = offsetAppliesToSound ? tick + m_offset : tick;\n",
            new_tempo_decl,
        )
        _replace_once(
            source,
            """            m_score->setTempo(tempoTick, tpo);

            m_pass2.addElemOffset(t, m_track, placement(), measure, tick + m_offset);""",
            """            m_score->setTempo(tempoTick, tpo);

            m_pass2.addElemOffset(t, m_track, placement(), measure, tempoTick);""",
        )
        return
    else:
        lookup = "canAddTempoText(m_score->tempomap(), tick.ticks())"
        if block.count(lookup) != 3 or block.count("m_score->setTempo(tick,") != 2:
            raise RuntimeError("Check the MusicXML tempo import call sites")
        updated = new_tempo_decl + block
        updated = updated.replace(lookup, "canAddTempoText(m_score->tempomap(), tempoTick.ticks())")
        updated = updated.replace("m_score->setTempo(tick,", "m_score->setTempo(tempoTick,")
        updated = updated.replace(
            "            m_score->setTempo(tempoTick, tpo);\n\n            m_pass2.addElemOffset(t, m_track, placement(), measure, tick + m_offset);",
            "            m_score->setTempo(tempoTick, tpo);\n\n            m_pass2.addElemOffset(t, m_track, placement(), measure, tempoTick);",
        )
        updated = updated.replace("            // TBD may want ro use tick + _offset if sound is affected\n", "")
        _replace_once(source, block, updated)


def patch_musicxml_gscore_uncertain_roundtrip() -> None:
    """Preserve `GSCORE_UNCERTAIN:...` <other-direction> markers across MuseScore MusicXML/.mscz round-trips (B12-06)."""
    base = MS_ROOT / "src/importexport/musicxml/internal"
    imp_path = base / "import/importmusicxmlpass2.cpp"
    exp_path = base / "export/exportmusicxml.cpp"

    _replace_once(
        imp_path,
        """        String t = m_e.readText();
        String val = muse::value(otherDirectionStrings, t);""",
        """        String t = m_e.readText();
        const String tTrim = String::fromQString(t.toQString().trimmed());
        if (tTrim.startsWith(u"GSCORE_UNCERTAIN:")) {
            StaffText* st = Factory::createStaffText(m_score->dummy()->segment());
            st->setPlainText(tTrim);
            st->setVisible(false);
            st->setAutoplace(false);
            m_elems.push_back(st);
            return;
        }
        String val = muse::value(otherDirectionStrings, t);""",
    )

    _replace_once(
        exp_path,
        """    if (text->plainText().empty()) {
        // sometimes empty Texts are present, exporting would result
        // in invalid MusicXML (as an empty direction-type would be created)
        return;
    }""",
        """    if (text->plainText().empty()) {
        // sometimes empty Texts are present, exporting would result
        // in invalid MusicXML (as an empty direction-type would be created)
        return;
    }

    if (text->plainText().startsWith(u"GSCORE_UNCERTAIN:")) {
        directionTag(m_xml, m_attr, text);
        m_xml.startElement("direction-type");
        m_xml.tag("other-direction", text->plainText());
        m_xml.endElement();
        directionETag(m_xml, staff, offset);
        return;
    }""",
    )

    _replace_once(
        exp_path,
        """bool ExportMusicXml::canWrite(const EngravingItem* e)
{
    return e->visible() || configuration()->exportInvisibleElements();
}""",
        """bool ExportMusicXml::canWrite(const EngravingItem* e)
{
    if (e && e->isStaffText() && toTextBase(e)->plainText().startsWith(u"GSCORE_UNCERTAIN:")) {
        return true;
    }
    return e->visible() || configuration()->exportInvisibleElements();
}""",
    )

    # B12-06: Preserve invisible TempoText (<sound tempo="..."/> + beat offset) across MusicXML/.mscz round-trips,
    # even when the tempo falls between note attacks (annotationsWithoutNote) or is hoisted to measure-level <sound><offset>!
    _replace_once(
        exp_path,
        "    void tempoSound(TempoText const* const text);",
        "    void tempoSound(TempoText const* const text, const bool writeOffset = false);",
    )
    _replace_once(
        exp_path,
        """void ExportMusicXml::tempoSound(TempoText const* const text)
{
    // Format tempo with maximum 2 decimal places, because in some MuseScore files tempo is stored
    // imprecisely and this could cause rounding errors (e.g. 92 BPM would be saved as 91.9998).
    BeatsPerMinute bpm = text->tempo().toBPM();
    if (text->isATempo() || text->isTempoPrimo()) {
        bpm = m_score->tempomap()->tempo(text->tick().ticks()).toBPM();
    }
    double bpmRounded = round(bpm.val * 100) / 100;
    m_xml.tag("sound", { { "tempo", bpmRounded } });
}""",
        """void ExportMusicXml::tempoSound(TempoText const* const text, const bool writeOffset)
{
    // Format tempo with maximum 2 decimal places, because in some MuseScore files tempo is stored
    // imprecisely and this could cause rounding errors (e.g. 92 BPM would be saved as 91.9998).
    BeatsPerMinute bpm = text->tempo().toBPM();
    if (text->isATempo() || text->isTempoPrimo()) {
        bpm = m_score->tempomap()->tempo(text->tick().ticks()).toBPM();
    }
    double bpmRounded = round(bpm.val * 100) / 100;
    const int offset = writeOffset ? calculateTimeDeltaInDivisions(text->tick(), tick(), m_div) : 0;
    if (offset) {
        m_xml.startElement("direction");
        m_xml.startElement("direction-type");
        m_xml.tag("words");
        m_xml.endElement();
        m_xml.tag("offset", { { "sound", "yes" } }, offset);
        m_xml.tag("sound", { { "tempo", bpmRounded } });
        m_xml.endElement();
    } else {
        m_xml.tag("sound", { { "tempo", bpmRounded } });
    }
}""",
    )
    _replace_once(
        exp_path,
        """        if (e->isTempoText()) {
            exp->tempoSound(toTempoText(e));""",
        """        if (e->isTempoText()) {
            exp->tempoSound(toTempoText(e), true);""",
    )
    _replace_once(
        exp_path,
        """                if (!element->isFiguredBass() && !element->isHarmony()) {               // handled elsewhere
                    if (!exp->canWrite(element)) {
                        continue;
                    }""",
        """                if (!element->isFiguredBass() && !element->isHarmony()) {               // handled elsewhere
                    if (!exp->canWrite(element) && !element->isTempoText()
                        && !(element->isSystemText() && toStaffTextBase(element)->swing())) {
                        continue;
                    }""",
    )
    imp_txt_s = imp_path.read_text(encoding="utf-8")
    if "sndOffset = m_pass1.calcTicks(m_e.readInt(), m_divs, &m_e);" in imp_txt_s:
        _replace_once(
            imp_path,
            "sndOffset = m_pass1.calcTicks(m_e.readInt(), m_divs, &m_e);",
            "sndOffset = gmParseMusicXmlOffsetTicks(m_e.readText(), m_divs, m_pass1, &m_e);",
        )
    else:
        _replace_once(
            imp_path,
            """        } else if (m_e.name() == "sound") {
            tempoString = m_e.attribute("tempo");
            m_e.skipCurrentElement();""",
            """        } else if (m_e.name() == "sound") {
            const String sndTempo = m_e.attribute("tempo");
            Fraction sndOffset(0, 1);
            while (m_e.readNextStartElement()) {
                if (m_e.name() == "offset") {
                    sndOffset = gmParseMusicXmlOffsetTicks(m_e.readText(), m_divs, m_pass1, &m_e);
                } else {
                    m_e.skipCurrentElement();
                }
            }
            if (!sndTempo.empty()) {
                if (sndOffset.isNotZero()) {
                    Fraction sndTick = time + mTime + sndOffset;
                    if (sndTick < time) {
                        sndTick = time;
                    }
                    if (canAddTempoText(m_score->tempomap(), sndTick.ticks())) {
                        double tpo = sndTempo.toDouble() / 60;
                        TempoText* t = Factory::createTempoText(m_score->dummy()->segment());
                        t->setXmlText(String(u"%1 = %2").arg(TempoText::duration2tempoTextString(TDuration(DurationType::V_QUARTER)),
                                                             sndTempo));
                        t->setVisible(false);
                        t->setTempo(tpo);
                        t->setFollowText(true);
                        m_score->setTempo(sndTick, tpo);
                        addElemOffset(t, m_pass1.trackForPart(partId), u"above", measure, sndTick);
                    }
                } else {
                    tempoString = sndTempo;
                }
            }""",
            marker="const String sndTempo = m_e.attribute(\"tempo\");",
        )
    print("  [OK]   patched MuseScore MusicXML import/export for lossless GSCORE_UNCERTAIN & hidden Tempo round-trip")


def patch_dialog_button_contrast() -> None:
    """Give dark accent buttons (e.g. Option A #9E2A3B / Dark #C44557) a crisp #FFFFFF foreground."""
    path = MS_ROOT / "src/framework/uicomponents/qml/Muse/UiComponents/FlatButton.qml"
    old_check = '&& (Qt.colorEqual(normalColor, "#A62C3D") || Qt.colorEqual(normalColor, "#C44557"))) {'
    new_check = '&& (Qt.colorEqual(normalColor, "#9E2A3B") || Qt.colorEqual(normalColor, "#A62C3D") || Qt.colorEqual(normalColor, "#C44557") || (0.299 * normalColor.r + 0.587 * normalColor.g + 0.114 * normalColor.b) < 0.55)) {'
    fb_text = path.read_text(encoding="utf-8")
    if old_check in fb_text:
        path.write_text(fb_text.replace(old_check, new_check, 1), encoding="utf-8", newline="\n")
        print("  [OK]   upgraded FlatButton.qml accent contrast for #9E2A3B & dark accents")
    _replace_once(
        path,
        "    property color iconColor: ui.theme.fontPrimaryColor",
        f"""    readonly property color defaultLabelColor: {{
        if (accentButton && !transparent
                {new_check}
            return "#FFFFFF"
        }}
        return ui.theme.fontPrimaryColor
    }}
    property color iconColor: defaultLabelColor""",
        marker="readonly property color defaultLabelColor:",
    )
    for align in ("HCenter", "VCenter"):
        anchor = f"                Layout.alignment: Qt.Align{align}\n                text: root.text"
        _replace_once(path, anchor, anchor + "\n                color: root.defaultLabelColor")


def patch_modified_window_title() -> None:
    """Expose the same save state to the OS and the Windows embedding host."""
    app_window = MS_ROOT / "src/appshell/qml/MuseScore/AppShell/AppWindow.qml"
    _replace_once(
        app_window,
        "    title: titleProvider.title",
        '    title: (titleProvider.fileModified ? "* " : "") + titleProvider.title',
    )


def patch_qa_directories() -> None:
    """Qt on Windows uses system known folders even with a private process environment."""
    main = MS_ROOT / "src/app/main.cpp"
    config = MS_ROOT / "src/framework/global/internal/globalconfiguration.cpp"
    settings = MS_ROOT / "src/framework/global/settings.cpp"
    _replace_once(main, "#include <QStyleHints>",
                  "#include <QStyleHints>\n#include <QDir>\n#include <QSettings>")
    anchor = "        QCoreApplication::setApplicationName(qaName);"
    _replace_once(main, anchor, anchor + """
        const QString root = qEnvironmentVariable("GRACEFUL_MELODY_SELFTEST_DIR").trimmed();
        if (root.isEmpty() || !QDir::isAbsolutePath(root)) {
            return EXIT_FAILURE;
        }
        qputenv("QSG_RHI_DISABLE_DISK_CACHE", "1");
        const QString profile = QDir(root).absoluteFilePath(QStringLiteral("QtProfile/") + qaName);
        if (!QDir().mkpath(profile)) {
            return EXIT_FAILURE;
        }
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, profile + "/Config");
        QSettings::setPath(QSettings::IniFormat, QSettings::SystemScope, profile + "/Config");""")
    for func, leaf in (
        ("appConfigPath", "Config"), ("resolveUserAppDataPath", "Local"),
        ("userDataPath", "Documents"), ("homePath", "Home"), ("downloadsPath", "Downloads"),
        ("documentsPath", "Documents"), ("genericDataPath", "Local"),
    ):
        anchor = f"GlobalConfiguration::{func}() const\n{{"
        replacement = anchor + """
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        const QDir root(qEnvironmentVariable("GRACEFUL_MELODY_SELFTEST_DIR").trimmed());
        return root.absoluteFilePath(QStringLiteral("QtProfile/") + QCoreApplication::applicationName()
                                     + QStringLiteral("/%s"));
    }""" % leaf
        _replace_once(config, anchor, replacement)
    _replace_once(settings, "    m_settings = new QSettings();",
                  """    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        const QDir root(qEnvironmentVariable("GRACEFUL_MELODY_SELFTEST_DIR").trimmed());
        const auto file = root.absoluteFilePath(QStringLiteral("QtProfile/") + QCoreApplication::applicationName()
                                                + QStringLiteral("/Config/settings.ini"));
        m_settings = new QSettings(file, QSettings::IniFormat);
    } else {
        m_settings = new QSettings();
    }""")
    _replace_once(settings, "#include <QDateTime>", "#include <QDateTime>\n#include <QCoreApplication>")


def patch_bundled_demo_saving() -> None:
    """Keep the supplied example intact. Other projects with the same name remain editable."""
    base = MS_ROOT / "src/project/internal"
    header = base / "notationproject.h"
    project = base / "notationproject.cpp"
    actions = base / "projectactionscontroller.cpp"
    config = base / "projectconfiguration.cpp"
    _replace_once(header, "    static QString scoreDefaultTitle();",
                  "    static QString scoreDefaultTitle();\n    static bool isBundledDemo(const muse::io::path_t& path);")
    _replace_once(project, "#include <QBuffer>",
                  "#include <QBuffer>\n#include <QCoreApplication>\n#include <QFileInfo>")
    anchor = "bool NotationProject::isNewlyCreated() const"
    _replace_once(project, anchor, """bool NotationProject::isBundledDemo(const muse::io::path_t& path)
{
    const QFileInfo file(path.toQString());
    if (file.fileName().compare(QStringLiteral("demo_canon.mscz"), Qt::CaseInsensitive) != 0) {
        return false;
    }
    const QDir bin(QCoreApplication::applicationDirPath());
    for (const auto& folder : { "../assets", "assets", "../Resources/assets", "../runtime/app/assets", "../Resources/runtime/app/assets", "runtime/app/assets" }) {
        const QFileInfo demo(bin, QString::fromLatin1(folder) + QStringLiteral("/demo_canon.mscz"));
        // QFileInfo equality alone can match two nonexistent files with empty canonical paths.
        if (demo.isFile() && (QDir::cleanPath(file.absoluteFilePath()).compare(
                                QDir::cleanPath(demo.absoluteFilePath()), Qt::CaseInsensitive) == 0
                              || (file.isFile() && file == demo))) {
            return true;
        }
    }
    return false;
}

""" + anchor, marker="bool NotationProject::isBundledDemo(")
    np_txt = project.read_text(encoding="utf-8")
    old_folders = 'for (const auto& folder : { "../assets", "assets", "../runtime/app/assets", "runtime/app/assets" }) {'
    new_folders = 'for (const auto& folder : { "../assets", "assets", "../Resources/assets", "../runtime/app/assets", "../Resources/runtime/app/assets", "runtime/app/assets" }) {'
    if old_folders in np_txt:
        project.write_text(np_txt.replace(old_folders, new_folders, 1), encoding="utf-8", newline="\n")
        print("  [OK]   upgraded notationproject.cpp with macOS Resources demo paths")
    anchor = "    muse::io::path_t savePath = path;\n\n    switch (saveMode) {"
    _replace_once(project, anchor, """    muse::io::path_t savePath = path;
    if (isBundledDemo(savePath.empty() ? m_path : savePath)) {
        return make_ret(io::Err::FSWriteError);
    }

    switch (saveMode) {""")
    _replace_once(actions, '#include "projectactionscontroller.h"',
                  '#include "projectactionscontroller.h"\n#include "notationproject.h"')
    anchor = "    const bool isExistingSave = saveMode == SaveMode::Save && !project->isNewlyCreated();"
    _replace_once(actions, anchor, """    if (!project) {
        return false;
    }
    // Never let Save or Ctrl+S silently overwrite the example in the installation directory.
    if (NotationProject::isBundledDemo(project->path()) && saveLocationType != SaveLocationType::Cloud) {
        saveLocationType = SaveLocationType::Local;
        if (saveMode == SaveMode::Save) {
            saveMode = SaveMode::SaveAs;
        }
    }
""" + anchor)
    anchor = "    if (folderPath.empty()) {\n        folderPath = userProjectsPath();"
    _replace_once(config, anchor, """    if (NotationProject::isBundledDemo(project->path())) {
        folderPath = userProjectsPath();
    }

""" + anchor)
    autosaver = base / "projectautosaver.cpp"
    _replace_once(
        autosaver,
        '#include "projectautosaver.h"',
        '#include "projectautosaver.h"\n#include "notationproject.h"',
        marker='#include "notationproject.h"',
    )
    _replace_once(
        autosaver,
        "bool ProjectAutoSaver::projectHasUnsavedChanges(const muse::io::path_t& projectPath) const\n{",
        """bool ProjectAutoSaver::projectHasUnsavedChanges(const muse::io::path_t& projectPath) const
{
    if (NotationProject::isBundledDemo(projectPath)) {
        return false;
    }""",
        marker="if (NotationProject::isBundledDemo(projectPath)) {\n        return false;",
    )
    _replace_once(
        autosaver,
        "    muse::io::path_t projectPath = this->projectPath(project);",
        """    muse::io::path_t projectPath = this->projectPath(project);
    if (NotationProject::isBundledDemo(projectPath)) {
        return;
    }""",
        marker="if (NotationProject::isBundledDemo(projectPath)) {\n        return;",
    )


def patch_saved_undo_state() -> None:
    """Keep the saved state attached to the music, including after branching or merging undo steps."""
    engraving = MS_ROOT / "src" / "engraving" / "editing"
    project = MS_ROOT / "src" / "project" / "internal" / "notationproject.cpp"
    anchor = "    bool isClean() const { return m_cleanState == m_stateList[m_currentIndex]; }"
    _replace_once(
        engraving / "undo.h", anchor,
        anchor + "\n    void markCurrentStateSaved() { m_cleanState = m_stateList[m_currentIndex]; }",
    )
    # Applying an unchanged staff property while redo is available has no commands to merge.
    _replace_once(
        engraving / "undo.cpp",
        "    if (startIdx >= m_macroList.size()) {",
        "    if (startIdx >= m_currentIndex || startIdx >= m_macroList.size()) {",
    )
    _replace_once(
        engraving / "undo.cpp",
        "    remove(startIdx + 1);   // TODO: remove from startIdx to curIdx only",
        """    const int mergedState = m_stateList[m_currentIndex];
    remove(startIdx + 1);
    m_stateList[m_currentIndex] = mergedState;""",
    )
    _replace_once(
        engraving / "undo.cpp",
        "    m_stateList.erase(m_stateList.begin() + m_currentIndex);",
        "    m_stateList.erase(m_stateList.begin() + m_currentIndex + 1);",
    )
    _replace_once(
        project, '#include "engraving/dom/masterscore.h"',
        '#include "engraving/dom/masterscore.h"\n#include "engraving/editing/undo.h"',
        marker='#include "engraving/editing/undo.h"',
    )
    _replace_once(
        project,
        "    m_isNewlyCreated = false;\n\n    setNeedSave(false);\n\n    setPath(path);",
        """    m_isNewlyCreated = false;

    // Save and Save As reach this point only after a successful write.
    if (auto* stack = m_masterNotation->masterScore()->undoStack()) {
        stack->markCurrentStateSaved();
    }
    setNeedSave(false);

    setPath(path);""",
    )
    # B12-R6-05: Expose notifying truncateRedoStack() on INotationUndoStack/NotationUndoStack so UndoHistoryModel immediately drops abandoned redo branches!
    inotation_undo = MS_ROOT / "src/notation/internal/inotationundostack.h"
    notation_undo_h = MS_ROOT / "src/notation/internal/notationundostack.h"
    notation_undo_cpp = MS_ROOT / "src/notation/internal/notationundostack.cpp"
    _replace_once(
        inotation_undo,
        "    virtual void mergeCommands(const size_t startIdx) = 0;",
        "    virtual void mergeCommands(const size_t startIdx) = 0;\n    virtual void truncateRedoStack() {}",
        marker="truncateRedoStack()",
    )
    _replace_once(
        notation_undo_h,
        "    void mergeCommands(size_t startIdx) override;",
        "    void mergeCommands(size_t startIdx) override;\n    void truncateRedoStack() override;",
        marker="void truncateRedoStack() override;",
    )
    _replace_once(
        notation_undo_cpp,
        """void NotationUndoStack::mergeCommands(size_t startIdx)
{
    IF_ASSERT_FAILED(undoStack()) {
        return;
    }

    undoStack()->mergeCommands(startIdx);
}""",
        """void NotationUndoStack::mergeCommands(size_t startIdx)
{
    IF_ASSERT_FAILED(undoStack()) {
        return;
    }

    undoStack()->mergeCommands(startIdx);
}

void NotationUndoStack::truncateRedoStack()
{
    IF_ASSERT_FAILED(undoStack()) {
        return;
    }
    if (!undoStack()->canRedo()) {
        return;
    }
    undoStack()->cleanRedoStack();
    notifyAboutStateChanged();
}""",
        marker="void NotationUndoStack::truncateRedoStack()",
    )


def patch_crash_minidump_and_dpi_clamp() -> None:
    """Install Win32 SEH Minidump crash handler in main.cpp and multi-monitor/DPI window clamping in guiapp.cpp."""
    main_cpp = MS_ROOT / "src" / "app" / "main.cpp"
    _replace_once(
        main_cpp,
        "#include <QSettings>",
        """#include <QSettings>
#include <QStandardPaths>
#ifdef Q_OS_WIN
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <dbghelp.h>
#include <cwchar>
#endif""",
        marker="#include <dbghelp.h>",
    )
    _replace_once(
        main_cpp,
        """static void app_init_qrc()""",
        """#ifdef Q_OS_WIN
static wchar_t g_gmCrashDumpDir[MAX_PATH * 2] = {};

static LONG WINAPI gmUnhandledExceptionFilter(EXCEPTION_POINTERS* excInfo)
{
    if (g_gmCrashDumpDir[0] != L'\\0') {
        SYSTEMTIME st;
        GetLocalTime(&st);
        wchar_t dumpPath[MAX_PATH * 2 + 96] = {};
        _snwprintf_s(
            dumpPath, _countof(dumpPath), _TRUNCATE,
            L"%s\\\\crash_%04u%02u%02u_%02u%02u%02u_pid%lu.dmp",
            g_gmCrashDumpDir,
            st.wYear, st.wMonth, st.wDay, st.wHour, st.wMinute, st.wSecond,
            static_cast<unsigned long>(GetCurrentProcessId()));
        HANDLE hFile = CreateFileW(dumpPath, GENERIC_WRITE, FILE_SHARE_READ, nullptr,
                                   CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (hFile != INVALID_HANDLE_VALUE) {
            HMODULE hDbgHelp = LoadLibraryW(L"DbgHelp.dll");
            if (hDbgHelp) {
                using MiniDumpWriteDumpFn = BOOL(WINAPI*)(
                    HANDLE, DWORD, HANDLE, MINIDUMP_TYPE,
                    PMINIDUMP_EXCEPTION_INFORMATION,
                    PMINIDUMP_USER_STREAM_INFORMATION,
                    PMINIDUMP_CALLBACK_INFORMATION);
                auto pWrite = reinterpret_cast<MiniDumpWriteDumpFn>(
                    GetProcAddress(hDbgHelp, "MiniDumpWriteDump"));
                if (pWrite) {
                    MINIDUMP_EXCEPTION_INFORMATION mei = {};
                    mei.ThreadId = GetCurrentThreadId();
                    mei.ExceptionPointers = excInfo;
                    mei.ClientPointers = FALSE;
                    pWrite(GetCurrentProcess(), GetCurrentProcessId(), hFile,
                           static_cast<MINIDUMP_TYPE>(MiniDumpNormal | MiniDumpWithThreadInfo),
                           excInfo ? &mei : nullptr, nullptr, nullptr);
                }
                FreeLibrary(hDbgHelp);
            }
            CloseHandle(hFile);
        }
    }
    const DWORD code = (excInfo && excInfo->ExceptionRecord) ? excInfo->ExceptionRecord->ExceptionCode : 0xE0474D01u;
    TerminateProcess(GetCurrentProcess(), code);
    return EXCEPTION_EXECUTE_HANDLER;
}

static void installGracefulMelodyCrashDumpHandler()
{
    QString dumpDir;
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        const QString root = qEnvironmentVariable("GRACEFUL_MELODY_SELFTEST_DIR").trimmed();
        if (!root.isEmpty() && QDir::isAbsolutePath(root)) {
            dumpDir = QDir(root).absoluteFilePath(QStringLiteral("UserData/crash_dumps"));
        }
    } else {
        const QString base = QStandardPaths::writableLocation(QStandardPaths::GenericDataLocation);
        if (!base.isEmpty()) {
            dumpDir = QDir(base).absoluteFilePath(QStringLiteral("GracefulMelody/UserData/crash_dumps"));
        }
    }
    if (!dumpDir.isEmpty()) {
        QDir().mkpath(dumpDir);
        const std::wstring native = QDir::toNativeSeparators(dumpDir).toStdWString();
        if (native.size() < _countof(g_gmCrashDumpDir)) {
            wcsncpy_s(g_gmCrashDumpDir, _countof(g_gmCrashDumpDir), native.c_str(), _TRUNCATE);
        }
    }
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX);
    SetUnhandledExceptionFilter(gmUnhandledExceptionFilter);
}
#endif

static void app_init_qrc()""",
        marker="gmUnhandledExceptionFilter",
    )
    _replace_once(
        main_cpp,
        """#ifndef MUSE_MODULE_DIAGNOSTICS_CRASHPAD_CLIENT
    signal(SIGSEGV, crashCallback);
    signal(SIGILL, crashCallback);
    signal(SIGFPE, crashCallback);
#endif""",
        """#if !defined(MUSE_MODULE_DIAGNOSTICS_CRASHPAD_CLIENT) && !defined(Q_OS_WIN)
    signal(SIGSEGV, crashCallback);
    signal(SIGILL, crashCallback);
    signal(SIGFPE, crashCallback);
#endif""",
        marker="!defined(MUSE_MODULE_DIAGNOSTICS_CRASHPAD_CLIENT) && !defined(Q_OS_WIN)",
    )
    _replace_once(
        main_cpp,
        '    QCoreApplication::setApplicationVersion("1.0.0-beta2");',
        '''    QCoreApplication::setApplicationVersion("1.0.0-beta2");
#ifdef Q_OS_WIN
    installGracefulMelodyCrashDumpHandler();
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")
        && qEnvironmentVariableIsSet("GM_QA_CRASH_DUMP_SELFCHECK")) {
        RaiseException(0xE0474D01u, EXCEPTION_NONCONTINUABLE, 0, nullptr);
    }
#endif''',
        marker="installGracefulMelodyCrashDumpHandler();",
    )

    guiapp_cpp = MS_ROOT / "src" / "app" / "internal" / "guiapp.cpp"
    _replace_once(
        guiapp_cpp,
        "#include <QQuickWindow>",
        "#include <QGuiApplication>\n#include <QQuickWindow>\n#include <QScreen>\n#include <algorithm>",
        marker="#include <QScreen>",
    )
    _replace_once(
        guiapp_cpp,
        "static int m_lastId = 0;",
        """static int m_lastId = 0;

static QRect clampWindowRectToScreens(const QRect& winRect, const QList<QRect>& availRects, const QRect& primaryAvail)
{
    if (availRects.isEmpty() || !primaryAvail.isValid()) {
        return winRect;
    }
    for (const QRect& sr : availRects) {
        const QRect inter = winRect.intersected(sr);
        const bool titleVisible = winRect.top() >= sr.top() - 8 && winRect.top() <= sr.bottom() - 32;
        if (inter.width() >= 120 && inter.height() >= 60 && titleVisible
            && winRect.width() <= sr.width() && winRect.height() <= sr.height()) {
            return winRect;
        }
    }
    QRect target = primaryAvail;
    int bestArea = -1;
    for (const QRect& sr : availRects) {
        const QRect inter = winRect.intersected(sr);
        const int area = inter.isValid() ? (inter.width() * inter.height()) : 0;
        if (area > bestArea) {
            bestArea = area;
            target = sr;
        }
    }
    const int w = std::clamp(winRect.width(), std::min(640, target.width()), target.width());
    const int h = std::clamp(winRect.height(), std::min(480, target.height()), target.height());
    const int x = std::clamp(winRect.x(), target.left(), std::max(target.left(), target.right() - w + 1));
    const int y = std::clamp(winRect.y(), target.top(), std::max(target.top(), target.bottom() - h + 1));
    return QRect(x, y, w, h);
}

static void clampLiveWindowToScreens(QQuickWindow* w)
{
    if (!w || qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        return;
    }
    if (w->visibility() == QWindow::Minimized || w->visibility() == QWindow::Maximized || w->visibility() == QWindow::FullScreen) {
        return;
    }
    QList<QRect> avails;
    for (QScreen* s : QGuiApplication::screens()) {
        if (s && s->availableGeometry().isValid()) {
            avails.append(s->availableGeometry());
        }
    }
    QScreen* primary = QGuiApplication::primaryScreen();
    const QRect primaryAvail = primary ? primary->availableGeometry() : (avails.isEmpty() ? QRect() : avails.first());
    const QRect cur = w->geometry();
    const QRect clamped = clampWindowRectToScreens(cur, avails, primaryAvail);
    if (clamped != cur) {
        w->setGeometry(clamped);
    }
}""",
        marker="clampWindowRectToScreens",
    )
    _replace_once(
        guiapp_cpp,
        """        if (w && qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
            w->setFlag(Qt::WindowDoesNotAcceptFocus, true);
            w->setGeometry(-24000, -24000, 1920, 1080);
        }""",
        """        if (w && qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
            w->setFlag(Qt::WindowDoesNotAcceptFocus, true);
            w->setGeometry(-24000, -24000, 1920, 1080);
        } else if (w) {
            QTimer::singleShot(150, w, [w]() { clampLiveWindowToScreens(w); });
            QObject::connect(qGuiApp, &QGuiApplication::screenRemoved, w, [w](QScreen*) {
                QTimer::singleShot(100, w, [w]() { clampLiveWindowToScreens(w); });
            });
        }""",
        marker="clampLiveWindowToScreens(w);",
    )


def patch_audio_player_uaf_and_sequence_race() -> None:
    """Fix upstream MuseScore 4.7.8 audio Player RPC UAF & rapid project-swap sequence race.

    When a project is swapped in-place, PlaybackController resets the active sequence and
    destroys the previous Player while GetPlaybackStatus/GetPlaybackPosition RPC replies
    are still in flight on the audio thread. Using std::enable_shared_from_this + weak_ptr
    in Player and an epoch guard in PlaybackController eliminates the UAF permanently.
    """
    player_h = MS_ROOT / "src" / "framework" / "audio" / "main" / "internal" / "player.h"
    _replace_once(
        player_h,
        '#include "../iplayer.h"\n\n#include "global/async/asyncable.h"\n\n#include "modularity/ioc.h"\n#include "audio/common/rpc/irpcchannel.h"\n\nnamespace muse::audio {\nclass Player : public IPlayer, public async::Asyncable, public Contextable\n{\n    ContextInject<rpc::IRpcChannel> channel = { this };\n\npublic:\n    Player(const TrackSequenceId sequenceId, const muse::modularity::ContextPtr& iocCtx);',
        '#include <memory>\n\n#include "../iplayer.h"\n\n#include "global/async/asyncable.h"\n\n#include "modularity/ioc.h"\n#include "audio/common/rpc/irpcchannel.h"\n\nnamespace muse::audio {\nclass Player : public IPlayer, public async::Asyncable, public Contextable, public std::enable_shared_from_this<Player>\n{\n    ContextInject<rpc::IRpcChannel> channel = { this };\n\npublic:\n    Player(const TrackSequenceId sequenceId, const muse::modularity::ContextPtr& iocCtx);\n    ~Player() override;',
        marker="std::enable_shared_from_this<Player>",
    )
    _replace_once(
        player_h,
        '    secs_t m_playbackPosition = 0.0;\n    async::Channel<secs_t> m_playbackPositionChanged;\n};',
        '    secs_t m_playbackPosition = 0.0;\n    async::Channel<secs_t> m_playbackPositionChanged;\n    rpc::StreamId m_statusStreamId = 0;\n    rpc::StreamId m_positionStreamId = 0;\n};',
        marker="m_statusStreamId",
    )

    player_cpp = MS_ROOT / "src" / "framework" / "audio" / "main" / "internal" / "player.cpp"
    _replace_once(
        player_cpp,
        '''Player::Player(const TrackSequenceId sequenceId, const muse::modularity::ContextPtr& iocCtx)
    : Contextable(iocCtx), m_sequenceId(sequenceId)
{
}

void Player::init()
{
    ONLY_AUDIO_MAIN_THREAD;

    //! NOTE Subscribe and request initial state

    {
        m_playbackStatusChanged.onReceive(this, [this](PlaybackStatus st) {
            m_playbackStatus = st;
        });

        Msg msg = rpc::make_request(Method::GetPlaybackStatus, RpcPacker::pack(m_sequenceId));
        channel()->send(msg, [this](const Msg& res) {
            ONLY_AUDIO_MAIN_THREAD;
            PlaybackStatus status = PlaybackStatus::Stopped;
            StreamId streamId = 0;
            IF_ASSERT_FAILED(RpcPacker::unpack(res.data, status, streamId)) {
                return;
            }

            channel()->addReceiveStream(StreamName::PlaybackStatusStream, streamId, m_playbackStatusChanged);
            //! NOTE Send initial state
            m_playbackStatusChanged.send(status);
        });
    }

    {
        m_playbackPositionChanged.onReceive(this, [this](const secs_t newPos) {
            m_playbackPosition = newPos;
        });

        Msg msg = rpc::make_request(Method::GetPlaybackPosition, RpcPacker::pack(m_sequenceId));
        channel()->send(msg, [this](const Msg& res) {
            ONLY_AUDIO_MAIN_THREAD;
            secs_t pos = 0.0;
            StreamId streamId = 0;
            IF_ASSERT_FAILED(RpcPacker::unpack(res.data, pos, streamId)) {
                return;
            }

            channel()->addReceiveStream(StreamName::PlaybackPositionStream, streamId, m_playbackPositionChanged);
            //! NOTE Send initial state
            m_playbackPositionChanged.send(pos);
        });
    }
}

TrackSequenceId Player::sequenceId() const
{
    ONLY_AUDIO_MAIN_THREAD;
    return m_sequenceId;
}

async::Promise<Ret> Player::prepareToPlay()
{
    ONLY_AUDIO_MAIN_THREAD;
    return async::make_promise<Ret>([this](auto resolve, auto) {
        ONLY_AUDIO_MAIN_THREAD;
        Msg msg = rpc::make_request(Method::PrepareToPlay, RpcPacker::pack(m_sequenceId));
        channel()->send(msg, [resolve](const Msg& res) {''',
        '''Player::Player(const TrackSequenceId sequenceId, const muse::modularity::ContextPtr& iocCtx)
    : Contextable(iocCtx), m_sequenceId(sequenceId)
{
}

Player::~Player()
{
    if (auto ch = channel()) {
        if (m_statusStreamId != 0) {
            ch->removeStream(m_statusStreamId);
            m_statusStreamId = 0;
        }
        if (m_positionStreamId != 0) {
            ch->removeStream(m_positionStreamId);
            m_positionStreamId = 0;
        }
    }
}

void Player::init()
{
    ONLY_AUDIO_MAIN_THREAD;

    //! NOTE Subscribe and request initial state
    std::weak_ptr<Player> weak = weak_from_this();

    {
        m_playbackStatusChanged.onReceive(this, [this](PlaybackStatus st) {
            m_playbackStatus = st;
        });

        Msg msg = rpc::make_request(Method::GetPlaybackStatus, RpcPacker::pack(m_sequenceId));
        channel()->send(msg, [weak](const Msg& res) {
            ONLY_AUDIO_MAIN_THREAD;
            auto self = weak.lock();
            if (!self) {
                return;
            }
            PlaybackStatus status = PlaybackStatus::Stopped;
            StreamId streamId = 0;
            IF_ASSERT_FAILED(RpcPacker::unpack(res.data, status, streamId)) {
                return;
            }

            if (self->m_statusStreamId != 0) {
                self->channel()->removeStream(self->m_statusStreamId);
            }
            self->m_statusStreamId = streamId;
            self->channel()->addReceiveStream(StreamName::PlaybackStatusStream, streamId, self->m_playbackStatusChanged);
            //! NOTE Send initial state
            self->m_playbackStatusChanged.send(status);
        });
    }

    {
        m_playbackPositionChanged.onReceive(this, [this](const secs_t newPos) {
            m_playbackPosition = newPos;
        });

        Msg msg = rpc::make_request(Method::GetPlaybackPosition, RpcPacker::pack(m_sequenceId));
        channel()->send(msg, [weak](const Msg& res) {
            ONLY_AUDIO_MAIN_THREAD;
            auto self = weak.lock();
            if (!self) {
                return;
            }
            secs_t pos = 0.0;
            StreamId streamId = 0;
            IF_ASSERT_FAILED(RpcPacker::unpack(res.data, pos, streamId)) {
                return;
            }

            if (self->m_positionStreamId != 0) {
                self->channel()->removeStream(self->m_positionStreamId);
            }
            self->m_positionStreamId = streamId;
            self->channel()->addReceiveStream(StreamName::PlaybackPositionStream, streamId, self->m_playbackPositionChanged);
            //! NOTE Send initial state
            self->m_playbackPositionChanged.send(pos);
        });
    }
}

TrackSequenceId Player::sequenceId() const
{
    ONLY_AUDIO_MAIN_THREAD;
    return m_sequenceId;
}

async::Promise<Ret> Player::prepareToPlay()
{
    ONLY_AUDIO_MAIN_THREAD;
    std::weak_ptr<Player> weak = weak_from_this();
    return async::make_promise<Ret>([weak](auto resolve, auto) {
        ONLY_AUDIO_MAIN_THREAD;
        auto self = weak.lock();
        if (!self) {
            (void)resolve(make_ret(Ret::Code::Cancel));
            return Promise<Ret>::dummy_result();
        }
        Msg msg = rpc::make_request(Method::PrepareToPlay, RpcPacker::pack(self->m_sequenceId));
        self->channel()->send(msg, [resolve](const Msg& res) {''',
        marker="Player::~Player()",
    )
    _replace_once(
        player_cpp,
        '''async::Promise<bool> Player::setLoop(const msecs_t fromMsec, const msecs_t toMsec)
{
    ONLY_AUDIO_MAIN_THREAD;
    return async::make_promise<bool>([this, fromMsec, toMsec](auto resolve, auto reject) {
        ONLY_AUDIO_MAIN_THREAD;
        Msg msg = rpc::make_request(Method::SetLoop, RpcPacker::pack(m_sequenceId, fromMsec, toMsec));
        channel()->send(msg, [resolve, reject](const Msg& res) {''',
        '''async::Promise<bool> Player::setLoop(const msecs_t fromMsec, const msecs_t toMsec)
{
    ONLY_AUDIO_MAIN_THREAD;
    std::weak_ptr<Player> weak = weak_from_this();
    return async::make_promise<bool>([weak, fromMsec, toMsec](auto resolve, auto reject) {
        ONLY_AUDIO_MAIN_THREAD;
        auto self = weak.lock();
        if (!self) {
            (void)resolve(false);
            return Promise<bool>::dummy_result();
        }
        Msg msg = rpc::make_request(Method::SetLoop, RpcPacker::pack(self->m_sequenceId, fromMsec, toMsec));
        self->channel()->send(msg, [resolve, reject](const Msg& res) {''',
        marker="std::weak_ptr<Player> weak = weak_from_this();\n    return async::make_promise<bool>",
    )

    pb_h = MS_ROOT / "src" / "playback" / "internal" / "playbackcontroller.h"
    _replace_once(
        pb_h,
        "    muse::audio::TrackSequenceId m_currentSequenceId = -1;",
        "    muse::audio::TrackSequenceId m_currentSequenceId = -1;\n    uint64_t m_projectEpoch = 0;",
        marker="uint64_t m_projectEpoch = 0;",
    )
    pb_cpp = MS_ROOT / "src" / "playback" / "internal" / "playbackcontroller.cpp"
    _replace_once(
        pb_cpp,
        '''    globalContext()->currentProjectChanged().onNotify(this, [this]() {
        if (m_currentSequenceId != -1) {
            resetCurrentSequence();
        }

        if (!globalContext()->currentProject()) {
            return;
        }

        m_loadingProgress.start();

        playback()->addSequence().onResolve(this, [this](const TrackSequenceId& sequenceId) {
            setupNewCurrentSequence(sequenceId);
        });
    });''',
        '''    globalContext()->currentProjectChanged().onNotify(this, [this]() {
        const uint64_t epoch = ++m_projectEpoch;
        if (m_currentSequenceId != -1) {
            resetCurrentSequence();
        }

        if (!globalContext()->currentProject()) {
            return;
        }

        m_loadingProgress.start();

        playback()->addSequence().onResolve(this, [this, epoch](const TrackSequenceId& sequenceId) {
            if (epoch != m_projectEpoch || !globalContext()->currentProject()) {
                playback()->removeSequence(sequenceId);
                return;
            }
            setupNewCurrentSequence(sequenceId);
        });
    });''',
        marker="const uint64_t epoch = ++m_projectEpoch;",
    )
    _replace_once(
        pb_cpp,
        '''void PlaybackController::setupNewCurrentSequence(const TrackSequenceId sequenceId)
{
    playback()->removeAllTracks(m_currentSequenceId);''',
        '''void PlaybackController::setupNewCurrentSequence(const TrackSequenceId sequenceId)
{
    if (m_currentSequenceId != -1 && m_currentSequenceId != sequenceId) {
        resetCurrentSequence();
    } else if (m_currentSequenceId != -1) {
        playback()->removeAllTracks(m_currentSequenceId);
    }''',
        marker="if (m_currentSequenceId != -1 && m_currentSequenceId != sequenceId)",
    )

    gc_cpp = MS_ROOT / "src" / "context" / "internal" / "globalcontext.cpp"
    _replace_once(
        gc_cpp,
        '''void GlobalContext::setCurrentProject(const INotationProjectPtr& project)
{
    if (m_currentProject == project) {
        return;
    }

    m_currentProject = project;

    INotationPtr notation = project ? project->masterNotation()->notation() : nullptr;
    doSetCurrentNotation(notation);

    m_currentProjectChanged.notify();
    m_currentNotationChanged.notify();
}''',
        '''void GlobalContext::setCurrentProject(const INotationProjectPtr& project)
{
    if (m_currentProject == project) {
        return;
    }

    // Keep previous project & notation alive until all currentProjectChanged/currentNotationChanged
    // subscribers finish detaching from MasterScore/signals/undo stacks.
    const INotationProjectPtr prevProject = m_currentProject;
    const INotationPtr prevNotation = m_currentNotation;

    m_currentProject = project;

    INotationPtr notation = project ? project->masterNotation()->notation() : nullptr;
    doSetCurrentNotation(notation);

    m_currentProjectChanged.notify();
    m_currentNotationChanged.notify();
    (void)prevProject;
    (void)prevNotation;
}''',
        marker="const INotationProjectPtr prevProject = m_currentProject;",
    )


def main() -> None:
    print("=== Applying Graceful Melody v0.3.0 Unified Native Fusion Patches ===")
    copy_native_files()
    patch_themes_and_canvas()
    patch_tuplet_breaths()
    patch_musicxml_direction_timing()
    patch_musicxml_gscore_uncertain_roundtrip()
    patch_file_drag_handling()
    patch_global_undo_redo_hooks()
    patch_saved_undo_state()
    patch_bundled_demo_saving()
    patch_modified_window_title()
    patch_dialog_button_contrast()
    patch_app_boot_and_identity()
    patch_qa_directories()
    patch_crash_minidump_and_dpi_clamp()
    patch_audio_player_uaf_and_sequence_race()
    patch_appshell_ui_and_cmake()
    print("=== ALL v0.3.0 FUSION PATCHES APPLIED SUCCESSFULLY ===")


if __name__ == "__main__":
    main()
