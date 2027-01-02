/*
 * SPDX-License-Identifier: GPL-3.0-only
 * 丝竹雅韵 (Graceful Melody) — Native C++20/Qt6 Orchestral Studio Controller
 */

#include "gracefulmelodycontroller_internal.h"

using namespace mu::appshell;
using namespace mu::appshell::gm_internal;
using namespace mu::notation;
using namespace mu::engraving;
using namespace muse;
using namespace muse::actions;

void GracefulMelodyController::maybeScheduleSelfTest()
{
    static bool s_scheduled = false;
    const QString outDir = qEnvironmentVariable("GRACEFUL_MELODY_SELFTEST_DIR").trimmed();
    if (outDir.isEmpty() || s_scheduled) {
        return;
    }
    s_scheduled = true;
    // Wait briefly until demo_canon finishes loading, then run non-intrusive automated QA!
    auto* poll = new QTimer(this);
    poll->setInterval(250);
    auto waitedMs = std::make_shared<int>(0);
    connect(poll, &QTimer::timeout, this, [this, poll, waitedMs, outDir]() {
        *waitedMs += 250;
        if (m_hasScore || *waitedMs >= 8000) {
            poll->stop();
            poll->deleteLater();
            QTimer::singleShot(900, this, [this, outDir]() { runNativeSelfTest(outDir); });
        }
    });
    poll->start();
}

void GracefulMelodyController::runNativeSelfTest(const QString& outDir)
{
    QDir().mkpath(outDir);
    auto findMainQQuickWindow = []() -> QQuickWindow* {
        for (QWindow* w : QGuiApplication::topLevelWindows()) {
            if (auto* qw = qobject_cast<QQuickWindow*>(w)) {
                if (qw->width() >= 600 && qw->height() >= 400) {
                    return qw;
                }
            }
        }
        return nullptr;
    };

    auto pump = [](int ms) {
        QEventLoop loop;
        QTimer::singleShot(ms, &loop, &QEventLoop::quit);
        loop.exec();
    };

    auto grabPng = [&](const QString& name) -> bool {
        QQuickWindow* qw = findMainQQuickWindow();
        if (!qw) return false;
        pump(350);
        const QImage img = qw->grabWindow();
        if (img.isNull()) return false;
        return img.save(outDir + QStringLiteral("/") + name);
    };

    auto itemByName = [&](const QString& objectName) -> QQuickItem* {
        auto* window = findMainQQuickWindow();
        if (!window) return nullptr;
        std::function<QQuickItem*(QQuickItem*)> visit = [&](QQuickItem* node) -> QQuickItem* {
            if (node->objectName() == objectName && node->isVisible()) return node;
            for (auto* child : node->childItems()) if (auto* hit = visit(child)) return hit;
            return nullptr;
        };
        return visit(window->contentItem());
    };
    auto clickItem = [&](QQuickItem* button) {
        if (!button || !button->isEnabled()) return false;
        auto* window = button->window();
        if (!window) return false;
        // A multi-line editor can be much taller than its viewport.
        QRectF visible = button->mapRectToScene(button->boundingRect())
                             .intersected(window->contentItem()->boundingRect());
        for (auto* ancestor = button->parentItem(); ancestor; ancestor = ancestor->parentItem()) {
            if (ancestor->clip()) visible = visible.intersected(ancestor->mapRectToScene(ancestor->boundingRect()));
        }
        if (visible.isEmpty()) return false;
        const QPointF pos = visible.center();
        const auto global = window->mapToGlobal(pos.toPoint());
        for (auto type : { QEvent::MouseButtonPress, QEvent::MouseButtonRelease }) {
            QMouseEvent event(type, pos, global, Qt::LeftButton,
                              type == QEvent::MouseButtonPress ? Qt::LeftButton : Qt::NoButton, Qt::NoModifier);
            QCoreApplication::sendEvent(window, &event);
        }
        pump(120);
        return true;
    };
    QJsonObject report;
    QJsonArray scrolls;
    auto click = [&](const QString& objectName) {
        if (qEnvironmentVariableIsSet("GM_QA_JP") || qEnvironmentVariableIsSet("GM_QA_SCAN_BOOK")) {
            // Wait for freshly visible QML layouts, and operate off-screen
            // rows using the same wheel events as a small laptop.
            pump(90);
            for (int attempt = 0; attempt < 10; ++attempt) {
                auto* item = itemByName(objectName);
                if (!item || !item->window()) break;
                auto* view = item->parentItem();
                while (view && (!view->clip() || !view->property("contentY").isValid())) view = view->parentItem();
                if (!view) break;
                const auto bounds = view->mapRectToScene(view->boundingRect());
                const auto button = item->mapRectToScene(item->boundingRect());
                if (attempt == 0) {
                    report["position_" + objectName] = QJsonArray { button.y(), button.height(), bounds.y(), bounds.bottom() };
                }
                if (bounds.contains(button.center())
                    || (button.height() >= bounds.height() && bounds.intersected(button).height() > 20)) break;
                const QPointF at(bounds.left() + 4, bounds.center().y());
                const int delta = button.center().y() > bounds.bottom() ? -120 : 120;
                const auto global = item->window()->mapToGlobal(at.toPoint());
                QWheelEvent event(at, global, QPoint(), QPoint(0, delta), Qt::NoButton, Qt::NoModifier, Qt::NoScrollPhase, false);
                QCoreApplication::sendEvent(item->window(), &event);
                scrolls.append(objectName);
                report["wheel"] = scrolls;
                pump(250);
            }
        }
        return clickItem(itemByName(objectName));
    };
    report[QStringLiteral("app_version")] = appVersion();
    report[QStringLiteral("has_score")] = m_hasScore;
    report[QStringLiteral("score_title")] = m_scoreTitle;
    report[QStringLiteral("measure_count")] = m_measureCount;
    report[QStringLiteral("rehearsal_mark_count")] = m_rehearsalMarks.size();
    report[QStringLiteral("theory_terms_count")] = m_theoryTerms.size();
    report[QStringLiteral("initial_dark_mode")] = isDarkMode();
    report[QStringLiteral("initial_zh_lang")] = isZhLang();

    if (qEnvironmentVariableIsSet("GM_QA_LICENSE_CACHE")
        && QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
        QJsonObject checks;
        const bool expectCached = qEnvironmentVariableIsSet("GM_QA_LICENSE_EXPECT_CACHED");
        // Snapshot t=0 hydrated status BEFORE any network refresh runs!
        report[QStringLiteral("initial_status")] = QJsonObject::fromVariantMap(m_omrProviderStatus);
        report[QStringLiteral("sidecar_before_refresh")] = (sharedSidecar().proc != nullptr);
        if (expectCached) {
            checks[QStringLiteral("hydrated_licensed_0ms")] =
                m_omrProviderStatus.value(QStringLiteral("valid")).toBool()
                && m_omrProviderStatus.value(QStringLiteral("mode")).toString() == QStringLiteral("licensed")
                && m_omrProviderStatus.value(QStringLiteral("cached")).toBool();
        } else {
            checks[QStringLiteral("hydrated_checking_0ms")] =
                m_omrProviderStatus.value(QStringLiteral("mode")).toString() == QStringLiteral("checking")
                && m_omrProviderStatus.value(QStringLiteral("has_license_key")).toBool();
        }
        // Trigger native C++ direct refresh (must NOT start Python sidecar!)
        refreshOmrProviderStatus();
        for (int i = 0; i < 120 && m_omrProviderRefreshing; ++i) pump(50);
        report[QStringLiteral("after_status")] = QJsonObject::fromVariantMap(m_omrProviderStatus);
        report[QStringLiteral("sidecar_after_refresh")] = (sharedSidecar().proc != nullptr);
        checks[QStringLiteral("zero_sidecar_spawn")] = (sharedSidecar().proc == nullptr);
        checks[QStringLiteral("live_verified")] =
            m_omrProviderStatus.value(QStringLiteral("reachable")).toBool()
            && !m_omrProviderStatus.value(QStringLiteral("cached")).toBool();
        checks[QStringLiteral("cache_file_exists")] =
            QFileInfo::exists(userDataRoot() + QStringLiteral("/omr_status_cache.json"));
        report[QStringLiteral("checks")] = checks;
        writeAtomic(outDir + QStringLiteral("/license_cache.json"), QJsonDocument(report).toJson(QJsonDocument::Indented));
        QTimer::singleShot(250, qApp, &QCoreApplication::quit);
        return;
    }

    if (qEnvironmentVariableIsSet("GM_QA_SHOWCASE")) {
        auto* window = findMainQQuickWindow();
        if (window && m_hasScore) {
            window->setVisibility(QWindow::Windowed);
            pump(250);
            window->setGeometry(20, 20, 1600, 900);
            pump(500);
            if (isDarkMode()) {
                toggleTheme();
                pump(300);
            }
            setLanguage(QStringLiteral("zh_CN"));
            setActiveMode(0);
            setShowOmrCompare(false);
            triggerZoomTwoPages();
            pump(350);
            runRustTheoryCheck();
            for (int i = 0; i < 60 && m_rustValidating; ++i) pump(100);
            m_statusBanner.clear();
            emit statusBannerChanged();
            pump(400);
            report[QStringLiteral("wf_00")] = grabPng(QStringLiteral("wf-00-main.png"));

            // Mode 1: OMR Intake with side-by-side original scan compare
            setActiveMode(1);
            const QString scanPath = qEnvironmentVariable("GRACEFUL_MELODY_SELFTEST_SCAN").trimmed();
            if (!scanPath.isEmpty() && QFileInfo::exists(scanPath)) {
                handleDroppedFile(scanPath);
                loadOmrCompareDemo(scanPath);
                for (int i = 0; i < 60 && m_omrComparePages.isEmpty() && m_omrPreviewImagePath.isEmpty(); ++i) pump(100);
            }
            pump(650);
            report[QStringLiteral("wf_01")] = grabPng(QStringLiteral("wf-01-omr-intake.png"));
            setShowOmrCompare(false);
            pump(300);

            // Mode 0: Rehearsal edit + instant Rust validation
            setActiveMode(0);
            triggerZoomTwoPages();
            pump(250);
            jumpToMeasure(10, 0, false);
            pump(200);
            insertQuickMarking(QStringLiteral("pizz."));
            insertQuickMarking(QStringLiteral("ff"));
            runRustTheoryCheck();
            for (int i = 0; i < 60 && m_rustValidating; ++i) pump(100);
            pump(400);
            report[QStringLiteral("wf_02")] = grabPng(QStringLiteral("wf-02-rehearsal-rust.png"));
            if (m_canUndo) undo();
            if (m_canUndo) undo();
            if (auto notation = globalContext() ? globalContext()->currentNotation() : nullptr) {
                if (auto interaction = notation->interaction()) interaction->clearSelection();
            }
            pump(250);

            // Mode 2: Orchestral Librarian Split & Cues
            setActiveMode(2);
            m_statusBanner.clear();
            emit statusBannerChanged();
            pump(450);
            report[QStringLiteral("wf_03")] = grabPng(QStringLiteral("wf-03-librarian-split.png"));

            // Mode 3: Jianpu Vector Draft
            setActiveMode(3);
            pump(250);
            runJianpuFromCurrent(QStringLiteral("movable"), 0);
            for (int i = 0; i < 160 && m_sidecarError.isEmpty() && (m_lastJianpuPdfPath.isEmpty() || m_jianpuPreviewPath.isEmpty()); ++i) pump(100);
            pump(500);
            report[QStringLiteral("wf_04")] = grabPng(QStringLiteral("wf-04-jianpu-vector.png"));

            // Mode 0: Dark Pit Theme
            setActiveMode(0);
            if (!isDarkMode()) {
                toggleTheme();
                pump(450);
            }
            triggerZoomTwoPages();
            pump(250);
            runRustTheoryCheck();
            for (int i = 0; i < 60 && m_rustValidating; ++i) pump(100);
            m_statusBanner.clear();
            emit statusBannerChanged();
            pump(450);
            report[QStringLiteral("wf_05")] = grabPng(QStringLiteral("wf-05-dark-pit.png"));

            // Mode 0: English Live UI (Warm Ivory)
            if (isDarkMode()) {
                toggleTheme();
                pump(400);
            }
            setLanguage(QStringLiteral("en"));
            pump(300);
            runRustTheoryCheck();
            for (int i = 0; i < 60 && m_rustValidating; ++i) pump(100);
            m_statusBanner.clear();
            m_sidecarMessage.clear();
            emit statusBannerChanged();
            emit sidecarStateChanged();
            pump(500);
            report[QStringLiteral("wf_06")] = grabPng(QStringLiteral("wf-06-multilang-en.png"));

            // Restore Chinese and capture About Modal with Browser Download button
            setLanguage(QStringLiteral("zh_CN"));
            m_updateInfo = {
                { QStringLiteral("channel"), QStringLiteral("beta") },
                { QStringLiteral("currentVersion"), appVersion() },
                { QStringLiteral("latestVersion"), QStringLiteral("v1.0.0") },
                { QStringLiteral("updateAvailable"), true },
                { QStringLiteral("assetName"), expectedPlatformInstallerName(QStringLiteral("1.0.0")) },
                { QStringLiteral("assetUrl"), QStringLiteral("https://github.com/swy2018/graceful-melody/releases") },
                { QStringLiteral("releaseUrl"), QStringLiteral("https://github.com/swy2018/graceful-melody/releases") },
                { QStringLiteral("assetSize"), static_cast<qint64>(480) * 1024 * 1024 },
                { QStringLiteral("sha256Url"), QStringLiteral("https://github.com/swy2018/graceful-melody/releases") },
            };
            emit updateStateChanged();
            broadcastStateToAllInstances(this);
            setShowAboutModal(true);
            pump(450);
            report[QStringLiteral("about_modal")] = grabPng(QStringLiteral("about-updater-preview.png"));
            setShowAboutModal(false);
        }
        writeAtomic(outDir + QStringLiteral("/showcase_report.json"), QJsonDocument(report).toJson(QJsonDocument::Indented));
        QTimer::singleShot(300, qApp, &QCoreApplication::quit);
        return;
    }

    if (qEnvironmentVariableIsSet("GM_QA_RECOVERY_PREP")
        && QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
        // 1. Verify multi-monitor / negative-coord / DPI clamping geometry math
        const QRect primary(0, 0, 1920, 1040);
        const QRect leftMon(-1920, 0, 1920, 1040);
        const QList<QRect> dual = { primary, leftMon };
        const QRect keptLeft = clampGeometryToScreensForQa(QRect(-1600, 80, 1200, 800), dual, primary);
        const QRect unplugged = clampGeometryToScreensForQa(QRect(4200, 120, 1400, 900), { primary }, primary);
        const QRect dpiShrunk = clampGeometryToScreensForQa(QRect(100, 100, 2600, 1600), { QRect(0, 0, 1280, 720) }, QRect(0, 0, 1280, 720));
        report[QStringLiteral("dpi_keep_left_ok")] = (keptLeft == QRect(-1600, 80, 1200, 800));
        report[QStringLiteral("dpi_unplugged_clamped_ok")] = primary.contains(unplugged);
        report[QStringLiteral("dpi_oversize_clamped_ok")] = (dpiShrunk.width() <= 1280 && dpiShrunk.height() <= 720 && dpiShrunk.top() >= 0);

        // 2. Verify read-only target PDF rejection + clear bilingual banner + untouched original
        const QString roPdf = outDir + QStringLiteral("/readonly_guard.pdf");
        QFile rf(roPdf);
        if (rf.open(QIODevice::WriteOnly | QIODevice::Truncate)) {
            rf.write("SENTINEL_RO");
            rf.close();
            rf.setPermissions(QFileDevice::ReadOwner | QFileDevice::ReadUser);
        }
        const bool roBlocked = !exportCurrentScorePdfTo(roPdf);
        QFile checkRo(roPdf);
        const bool roIntact = checkRo.open(QIODevice::ReadOnly) && checkRo.readAll() == "SENTINEL_RO";
        checkRo.close();
        checkRo.setPermissions(QFileDevice::ReadOwner | QFileDevice::WriteOwner | QFileDevice::ReadUser | QFileDevice::WriteUser);
        report[QStringLiteral("readonly_pdf_blocked")] = roBlocked && roIntact;
        report[QStringLiteral("readonly_banner")] = m_statusBanner;

        // 3. Edit score (+M2), persist crash-recovery autosave snapshot, write marker, then await OS TerminateProcess!
        const bool edited = applyIntervalTranspose(QStringLiteral("M2"), QString(), -1, true);
        const bool snapOk = edited && saveCrashRecoverySnapshotNow();
        QFile::copy(exportCurrentScoreTempXml(), outDir + QStringLiteral("/expected_after_edit.musicxml"));
        report[QStringLiteral("edited")] = edited;
        report[QStringLiteral("snapshot_ok")] = snapOk;
        report[QStringLiteral("manifest_exists")] = QFileInfo::exists(recoveryDir() + QStringLiteral("/recovery_manifest.json"));
        report[QStringLiteral("autosave_exists")] = QFileInfo::exists(recoveryDir() + QStringLiteral("/autosave.mscz"));
        report[QStringLiteral("pid")] = static_cast<qint64>(QCoreApplication::applicationPid());
        writeAtomic(outDir + QStringLiteral("/recovery_prep.json"), QJsonDocument(report).toJson(QJsonDocument::Indented));
        // Hold briefly so external harness can execute real Win32 TerminateProcess; safety _Exit(99) prevents hang
        QTimer::singleShot(15000, this, []() { std::_Exit(99); });
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_RECOVERY_CHECK")
        && QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
        if (QCoreApplication::arguments().size() > 1) {
            auto project = globalContext() ? globalContext()->currentProject() : nullptr;
            report[QStringLiteral("child_opened_path")] = project ? project->path().toQString() : QString();
            report[QStringLiteral("recovered_xml_ok")] = QFile::copy(exportCurrentScoreTempXml(), outDir + QStringLiteral("/recovered.musicxml"));
            writeAtomic(outDir + QStringLiteral("/recovery_check_child.json"), QJsonDocument(report).toJson(QJsonDocument::Indented));
            QTimer::singleShot(300, qApp, &QCoreApplication::quit);
            return;
        }
        report[QStringLiteral("detected_recovery")] = m_hasCrashRecovery;
        report[QStringLiteral("recovery_title")] = m_crashRecoveryTitle;
        report[QStringLiteral("recovery_time")] = m_crashRecoveryTime;
        const bool clicked = m_hasCrashRecovery && click(QStringLiteral("restoreRecoveryBtn"));
        report[QStringLiteral("clicked_restore")] = clicked;
        for (int i = 0; i < 40 && m_hasCrashRecovery; ++i) pump(100);
        // Wait for either same-window reload or child process export of recovered.musicxml
        for (int i = 0; i < 120 && !QFileInfo::exists(outDir + QStringLiteral("/recovery_check_child.json")); ++i) pump(100);
        report[QStringLiteral("cleared_after_restore")] = !m_hasCrashRecovery;
        report[QStringLiteral("manifest_cleared")] = !QFileInfo::exists(recoveryDir() + QStringLiteral("/recovery_manifest.json"));
        if (!QFileInfo::exists(outDir + QStringLiteral("/recovered.musicxml"))) {
            report[QStringLiteral("recovered_xml_ok")] = QFile::copy(exportCurrentScoreTempXml(), outDir + QStringLiteral("/recovered.musicxml"));
        } else {
            report[QStringLiteral("recovered_xml_ok")] = true;
        }
        const QString diagZip = exportDiagnosticsBundle();
        report[QStringLiteral("diag_zip")] = diagZip;
        writeAtomic(outDir + QStringLiteral("/recovery_check.json"), QJsonDocument(report).toJson(QJsonDocument::Indented));
        QTimer::singleShot(300, qApp, &QCoreApplication::quit);
        return;
    }

    if (qEnvironmentVariableIsSet("GM_QA_DICTIONARY_GUARD")
        && QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
        report["loaded"] = static_cast<int>(m_customSymbols.size());
        report["add"] = addCustomSymbol("QA scratch", "arco", "弓奏", "");
        report["add_message"] = m_statusBanner;
        report["remove"] = deleteCustomSymbol("qa_sentinel");
        report["remove_message"] = m_statusBanner;
        writeAtomic(outDir + "/guard.json", QJsonDocument(report).toJson());
        QTimer::singleShot(300, qApp, &QCoreApplication::quit);
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_DICTIONARY")
        && QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
        auto* window = findMainQQuickWindow();
        QJsonObject checks;
        if (window && m_hasScore && m_customSymbols.isEmpty()) {
            window->setVisibility(QWindow::Windowed);
            pump(200);
            window->setGeometry(-15000, -15000, 1050, 700);
            pump(400);
            auto key = [&](int code) {
                for (auto type : { QEvent::KeyPress, QEvent::KeyRelease }) {
                    QKeyEvent event(type, code, Qt::NoModifier);
                    QCoreApplication::sendEvent(window, &event);
                }
                pump(140);
            };
            auto input = [&](const QString& name, const QString& value) {
                auto* field = itemByName(name);
                if (!field || !field->hasActiveFocus()) return false;
                const QString before = field->property("text").toString();
                QKeyEvent press(QEvent::KeyPress, Qt::Key_unknown, Qt::NoModifier, value);
                QCoreApplication::sendEvent(window, &press);
                pump(80);
                return field->property("text").toString() == before + value;
            };
            auto snapshot = [&](const QString& name) {
                return QFile::copy(exportCurrentScoreTempXml(), outDir + "/" + name + ".musicxml");
            };
            checks["before"] = snapshot("before");
            checks["panel"] = click("rail4") && m_activeMode == 4;
            checks["empty"] = click("addSymMa") && m_customSymbols.isEmpty() && !m_statusBanner.isEmpty();
            checks["raw"] = click("csRaw") && input("csRaw", "mit D.");
            key(Qt::Key_Return);
            checks["canon"] = input("csCan", "con sord.");
            key(Qt::Key_Return);
            checks["meaning"] = input("csZh", "加弱音器");
            key(Qt::Key_Return);
            checks["add"] = m_customSymbols.size() == 1 && itemByName("csRaw") && itemByName("csRaw")->hasActiveFocus();
            checks["insert"] = click("use_mit D.") && m_canUndo && snapshot("muted");
            if (m_canUndo) undo();
            checks["undo"] = m_canRedo && snapshot("afterUndo");
            checks["duplicate"] = click("csRaw") && input("csRaw", "MIT D.") && click("csCan")
                && input("csCan", "arco") && click("addSymMa") && m_customSymbols.size() == 1;
            checks["language"] = isZhLang() && itemByName("languagePicker") != nullptr && (toggleLanguage(), !isZhLang());
            checks["prefix"] = click("dictionarySearch") && input("dictionarySearch", "klingen ");
            checks["alias"] = input("dictionarySearch", "lassen") && itemByName("dictionarySearch")
                && itemByName("dictionarySearch")->property("text").toString() == "klingen lassen"
                && itemByName("term_l.v.") && !itemByName("term_con sord.");
            grabPng("search.png");
            key(Qt::Key_Return);
            checks["enter"] = itemByName("dictionarySearch") && !itemByName("dictionarySearch")->hasActiveFocus();
            checks["term"] = click("term_l.v.") && m_canUndo && snapshot("vibrate");
            if (m_canUndo) undo();
            checks["remove"] = click("remove_mit D.") && m_customSymbols.isEmpty();
            checks["restore"] = (toggleLanguage(), isZhLang()) && snapshot("restored");
        }
        report["checks"] = checks;
        writeAtomic(outDir + "/symbols.json", QJsonDocument(report).toJson());
        QTimer::singleShot(300, qApp, &QCoreApplication::quit);
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_EMBED")) {
        const auto project = globalContext()->currentProject();
        const auto source = QDir(outDir).absoluteFilePath("save_test.mscz");
        const auto current = project ? project->path().toQString() : QString();
        report["opened"] = current;
        report["window"] = findMainQQuickWindow() != nullptr;
        report["profile"] = userDataRoot();
        QJsonObject steps;
        if (project && QFileInfo(current) == QFileInfo(source) && !QFileInfo(source).isSymLink()
            && QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
            pump(1200);
            steps["clean"] = !project->needSave().val;
            steps["edit"] = applyIntervalTranspose("M2", "", -1, true);
            pump(1500);
            steps["changed"] = project->needSave().val;
            if (project->needSave().val) triggerSaveScore();
            for (int i = 0; i < 50 && project->needSave().val; ++i) pump(100);
            steps["saved"] = !project->needSave().val;
            pump(1100);
        }
        report["steps"] = steps;
        writeAtomic(outDir + "/save.json", QJsonDocument(report).toJson());
        QTimer::singleShot(250, qApp, &QCoreApplication::quit);
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_DEMO_SAVE")) {
        const auto project = globalContext()->currentProject();
        auto* window = findMainQQuickWindow();
        const QString demo = findBundledDemoScore();
        const QString copy = outDir + "/demo_canon.mscz";
        QJsonObject checks;
        if (project && window && QFileInfo(demo).isFile() && !QFileInfo(copy).exists()
            && QFileInfo(demo) == QFileInfo(project->path().toQString())
            && QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
            QCoreApplication::setAttribute(Qt::AA_DontUseNativeDialogs);
            window->setVisibility(QWindow::Windowed);
            pump(200);
            window->setGeometry(-15000, -15000, 1280, 800);
            pump(480);
            auto readFile = [](const QString& name) {
                QFile file(name);
                return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray();
            };
            const auto seed = readFile(demo);
            checks["opened"] = !seed.isEmpty() && !project->needSave().val;
            checks["edited"] = click("preset_M2") && project->needSave().val;
            auto save = [&](bool cancel, bool keyboard) {
                int ticks = 0;
                bool seen = false;
                bool handled = false;
                QTimer driver;
                driver.setInterval(100);
                connect(&driver, &QTimer::timeout, this, [&]() {
                    auto* dialog = qobject_cast<QFileDialog*>(QApplication::activeModalWidget());
                    if (!dialog) return;
                    if (!seen) {
                        seen = true;
                        if (cancel) {
                            report["suggested"] = dialog->selectedFiles().value(0);
                            dialog->reject();
                            return;
                        }
                        dialog->setDirectory(outDir);
                        return;
                    }
                    if (++ticks > 15) { dialog->reject(); return; }
                    if (ticks == 3) {
                        if (auto* input = dialog->findChild<QLineEdit*>("fileNameEdit")) {
                            input->setText(QFileInfo(copy).fileName());
                        }
                    }
                    if (ticks == 5) {
                        report["picked"] = dialog->selectedFiles().value(0);
                        if (QFileInfo(dialog->selectedFiles().value(0)).absoluteFilePath()
                            != QFileInfo(copy).absoluteFilePath() || QFileInfo::exists(copy)) {
                            dialog->reject();
                            return;
                        }
                        handled = true;
                        static_cast<QDialog*>(dialog)->accept();
                    }
                });
                driver.start();
                if (keyboard) {
                    for (const auto type : {QEvent::KeyPress, QEvent::KeyRelease}) {
                        QKeyEvent e(type, Qt::Key_S, Qt::ControlModifier);
                        QCoreApplication::sendEvent(window, &e);
                    }
                } else if (!click("saveScore")) {
                    return false;
                }
                pump(400);
                driver.stop();
                return cancel ? seen : handled;
            };
            checks["cancel_shortcut"] = save(true, true) && project->needSave().val && !QFileInfo::exists(copy)
                && QFileInfo(project->path().toQString()) == QFileInfo(demo) && seed == readFile(demo);
            checks["save_button"] = save(false, false) && !project->needSave().val
                && QFileInfo(project->path().toQString()) == QFileInfo(copy) && QFileInfo(copy).size() > 0;
            if (checks.value("save_button").toBool()) {
                const auto saved = readFile(copy);
                checks["resave"] = click("uMa") && project->needSave().val && click("saveScore")
                    && !project->needSave().val && !readFile(copy).isEmpty() && saved != readFile(copy);
            }
            checks["intact"] = seed == readFile(demo);
            if (project->needSave().val) projectFilesController()->saveProject(muse::io::path_t(outDir + "/recovery.mscz"));
        }
        report["steps"] = checks;
        writeAtomic(outDir + "/demo_save.json", QJsonDocument(report).toJson());
        QTimer::singleShot(250, qApp, &QCoreApplication::quit);
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_SAVE")) {
        auto* window = findMainQQuickWindow();
        auto project = globalContext()->currentProject();
        const QString source = outDir + "/save_test.mscz";
        QJsonObject steps;
        if (window && project && QFileInfo(project->path().toQString()) == QFileInfo(source)
            && !QFileInfo(source).isSymLink() && QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
            window->setVisibility(QWindow::Windowed);
            pump(200);
            window->setGeometry(-15000, -15000, 1280, 800);
            pump(480);
            auto inspect = [&](const QString& key) {
                pump(350);
                auto* save = itemByName("saveScore");
                const bool dirty = project->needSave().val;
                report[key] = QJsonArray{dirty, save && save->property("modified").toBool(), itemByName("modifiedDot") != nullptr};
                return save && save->property("modified").toBool() == dirty
                    && dirty == (itemByName("modifiedDot") != nullptr);
            };
            auto persist = [&](const QString& name) {
                for (int i = 0; i < 60 && project->needSave().val; ++i) pump(100);
                return inspect(name) && !project->needSave().val
                    && QFile::copy(source, outDir + "/" + name + ".mscz");
            };
            auto shortcut = [&](Qt::Key code) {
                for (const auto type : {QEvent::KeyPress, QEvent::KeyRelease}) {
                    QKeyEvent e(type, code, Qt::ControlModifier);
                    QCoreApplication::sendEvent(window, &e);
                }
                pump(240);
            };
            steps["clean"] = inspect("loaded") && !project->needSave().val;
            steps["edit"] = click("preset_M2") && inspect("edited") && project->needSave().val;
            steps["button"] = click("saveScore") && persist("button");
            auto historyAt = [&](int index, const QString& name) {
                auto* list = itemByName("Undo/redo history");
                if (!list) return false;
                std::function<QQuickItem*(QQuickItem*)> findRow = [&](QQuickItem* item) -> QQuickItem* {
                    if (item->isVisible() && item->property("index").isValid()
                        && item->property("index").toInt() == index && item->property("isRedoable").isValid()) return item;
                    for (auto* child : item->childItems()) if (auto* row = findRow(child)) return row;
                    return nullptr;
                };
                auto* row = findRow(list);
                if (!row) return false;
                report[name + "_label"] = row->property("text").toString();
                const bool hit = clickItem(row);
                pump(220);
                return hit && inspect(name) && list->property("currentIndex").toInt() == index
                    && QFile::copy(exportCurrentScoreTempXml(), outDir + "/" + name + ".musicxml");
            };
            steps["history_open"] = click("history") && m_showHistoryTab;
            pump(260);
            grabPng("history.png");
            steps["history_start"] = historyAt(0, "history_start") && project->needSave().val && m_canRedo;
            if (m_canRedo) {
                auto notation = globalContext()->currentNotation();
                auto* stack = notation->elements()->msScore()->undoStack();
                const size_t count = stack->size();
                const size_t index = stack->currentIndex();
                stack->mergeCommands(index);
                steps["no_op_redo"] = count > index && stack->size() == count
                    && stack->currentIndex() == index && stack->canRedo() && !stack->isClean();
            }
            steps["history_saved"] = historyAt(1, "history_saved") && !project->needSave().val && !m_canRedo;
            steps["history_tools"] = click("editToolsTab") && !m_showHistoryTab;
            steps["history_tab"] = click("historyTab") && m_showHistoryTab && click("history") && !m_showHistoryTab;
            steps["undo"] = click("uMa") && inspect("undone") && project->needSave().val;
            shortcut(Qt::Key_S);
            steps["shortcut"] = persist("shortcut");
            steps["redo"] = click("rMa") && inspect("redone") && project->needSave().val;
            steps["menu"] = click("compactMenu") && click("menuSave") && persist("menu");
            if (qEnvironmentVariableIsSet("GM_QA_CLOSE")) {
                shortcut(Qt::Key_Z);
                steps["undo_saved"] = inspect("before_close") && project->needSave().val;
                bool prompted = false;
                QTimer cancel;
                cancel.setInterval(220);
                connect(&cancel, &QTimer::timeout, this, [&]() {
                    for (QWindow* dialog : QGuiApplication::topLevelWindows()) {
                        if (dialog == window || !dialog->isVisible() || dialog->width() < 180 || dialog->height() < 70) continue;
                        if (dialog->modality() == Qt::NonModal && dialog->transientParent() != window) continue;
                        report["prompt_title"] = dialog->title();
                        if (auto* quick = qobject_cast<QQuickWindow*>(dialog)) {
                            report["prompt_image"] = quick->grabWindow().save(outDir + "/confirmation.png");
                        }
                        prompted = true;
                        QPointer<QWindow> safe(dialog);
                        for (const auto type : { QEvent::KeyPress, QEvent::KeyRelease }) {
                            if (!safe) break;
                            QKeyEvent escape(type, Qt::Key_Escape, Qt::NoModifier);
                            QCoreApplication::sendEvent(safe, &escape);
                        }
                        return;
                    }
                });
                bool requested = false;
                if (project->needSave().val && projectFilesController()) {
                    cancel.start();
                    requested = click("closeWindowButton");
                    for (int i = 0; i < 30 && !prompted; ++i) pump(100);
                    pump(400);
                    cancel.stop();
                }
                steps["cancel_close"] = requested && prompted && window->isVisible()
                    && project == globalContext()->currentProject() && project->needSave().val;
                steps["back_to_saved"] = click("rMa") && inspect("back_to_saved") && !project->needSave().val;
                if (!project->needSave().val) {
                    const auto copy = outDir + "/copy.mscz";
                    steps["copy_is_not_save"] = click("uMa") && inspect("before_copy")
                        && project->needSave().val && projectFilesController()->saveProjectLocally(
                            muse::io::path_t(copy), mu::project::SaveMode::SaveCopy, false)
                        && QFileInfo(copy).size() > 0 && project->needSave().val
                        && QFileInfo(project->path().toQString()) == QFileInfo(source);
                    steps["branch"] = click("preset_P5") && inspect("branched") && project->needSave().val && !m_canRedo;
                    steps["save_branch"] = click("saveScore") && persist("branch");
                }
            }
            if (project->needSave().val) projectFilesController()->saveProject(muse::io::path_t(outDir + "/recovery.mscz"));
        }
        report["steps"] = steps;
        writeAtomic(outDir + "/save.json", QJsonDocument(report).toJson());
        QTimer::singleShot(250, qApp, &QCoreApplication::quit);
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_DROP")
        && QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
        const auto args = QCoreApplication::arguments();
        if (args.size() > 1) {
            auto project = globalContext()->currentProject();
            report["file"] = project ? project->path().toQString() : QString();
            writeAtomic(outDir + "/opened_drop.json", QJsonDocument(report).toJson());
            QTimer::singleShot(250, qApp, &QCoreApplication::quit);
            return;
        }
        auto* window = findMainQQuickWindow();
        auto* root = itemByName("qaStudioRoot");
        QJsonObject checks;
        if (window && root && m_hasScore) {
            window->setVisibility(QWindow::Windowed);
            pump(180);
            window->setGeometry(-16000, -16000, 1280, 800);
            pump(350);
            const auto file = [&](const QString& name) {return QUrl::fromLocalFile(outDir + "/" + name);};
            const QUrl photo = file("排练 #3 & 100%.PNG");
            const QUrl book = file("乐团 A+B.pdf");
            const QUrl score = file("演出 #2.mscz");
            auto deliver = [&](const QString& label, const QList<QUrl>& urls, bool accepted, bool leave = false) {
                QMimeData mime;
                mime.setUrls(urls);
                const QPoint pos = root->mapToScene(QPointF(220,180)).toPoint();
                QDragEnterEvent enter(pos, Qt::CopyAction, &mime, Qt::LeftButton, Qt::NoModifier);
                QCoreApplication::sendEvent(window, &enter);
                QDragMoveEvent move(pos, Qt::CopyAction, &mime, Qt::LeftButton, Qt::NoModifier);
                QCoreApplication::sendEvent(window, &move);
                pump(80);
                const bool hover = root->property("dragHovering").toBool();
                if (label == "leave") grabPng("hover.png");
                bool dropped = false;
                const bool nativeProject = label == "score" && enter.isAccepted() && move.isAccepted();
                if (leave || (!hover && !nativeProject)) {
                    QDragLeaveEvent exit;
                    QCoreApplication::sendEvent(window, &exit);
                } else {
                    QDropEvent drop(pos, Qt::CopyAction, &mime, Qt::LeftButton, Qt::NoModifier);
                    QCoreApplication::sendEvent(window, &drop);
                    dropped = drop.isAccepted() && drop.dropAction() == Qt::CopyAction;
                }
                pump(150);
                const bool cleared = !root->property("dragHovering").toBool();
                report[label] = QJsonArray {enter.isAccepted(), move.isAccepted(), hover, dropped, cleared};
                checks[label] = (hover || nativeProject) == accepted && dropped == (accepted && !leave) && cleared
                                && (accepted || (!enter.isAccepted() && !move.isAccepted()));
            };
            deliver("leave", {photo}, true, true);
            checks["leave_intact"] = m_activeMode == 0 && m_omrInputFilePath.isEmpty();
            deliver("photo", {photo}, true);
            checks["photo_route"] = m_activeMode == 1 && QFileInfo(m_omrInputFilePath) == QFileInfo(photo.toLocalFile());
            checks["range"] = click("omrPage1-3") && itemByName("omrPages") && itemByName("omrPages")->property("text") == "1-3";
            deliver("many", {book,photo}, false);
            deliver("remote", {QUrl("https://example.invalid/sheet.pdf")}, false);
            deliver("directory", {file("folder.pdf")}, false);
            deliver("missing", {file("missing.png")}, false);
            deliver("unknown", {file("remarks.txt")}, false);
            checks["kept"] = QFileInfo(m_omrInputFilePath) == QFileInfo(photo.toLocalFile());
            m_sidecarBusy = true;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            deliver("busy", {book}, false);
            checks["kept_busy"] = QFileInfo(m_omrInputFilePath) == QFileInfo(photo.toLocalFile());
            m_sidecarBusy = false;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            deliver("book", {book}, true);
            checks["book_route"] = m_activeMode == 1 && QFileInfo(m_omrInputFilePath) == QFileInfo(book.toLocalFile());
            checks["range_cleared"] = itemByName("omrPages") && itemByName("omrPages")->property("text").toString().isEmpty();
            report["input"] = m_omrInputFilePath;
            grabPng("dropped.png");
            writeAtomic(outDir + "/scan_drop.json", QJsonDocument(checks).toJson());
            deliver("score", {score}, true);
            for (int i = 0; i < 240 && !QFileInfo::exists(outDir + "/opened_drop.json"); ++i) pump(100);
            checks["opened"] = QFileInfo::exists(outDir + "/opened_drop.json") && !m_scoreModified;
        }
        report["checks"] = checks;
        writeAtomic(outDir + "/drop.json", QJsonDocument(report).toJson());
        QTimer::singleShot(250, qApp, &QCoreApplication::quit);
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_CREATE")
        && QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
        const Uri wizard("musescore://project/newscore");
        QJsonObject checks;
        const auto path = outDir + "/created.mscz";
        const bool reopen = QCoreApplication::arguments().contains(path);
        if (!reopen) {
            QPointer<QQuickWindow> view;
            for (auto* w : QGuiApplication::topLevelWindows()) {
                if (w->isVisible() && w->title() == "新建乐谱") view = qobject_cast<QQuickWindow*>(w);
            }
            auto lookup = [&](auto predicate) -> QQuickItem* {
                std::function<QQuickItem*(QQuickItem*)> visit = [&](QQuickItem* item) -> QQuickItem* {
                    if (!item->isVisible()) return nullptr;
                    if (predicate(item)) return item;
                    for (auto* child : item->childItems()) if (auto* found = visit(child)) return found;
                    return nullptr;
                };
                return view ? visit(view->contentItem()) : nullptr;
            };
            auto button = [&](const QString& label) {
                return lookup([&](QQuickItem* item) {
                    return item->property("accentButton").isValid() && item->property("text").toString() == label;
                });
            };
            auto add = [&](const QString& name) {
                QPointer<QQuickItem> item = lookup([&](QQuickItem* entry) {
                    return entry->property("name").toString() == name && entry->property("traits").isValid();
                });
                if (!item || !clickItem(item) || !item || !view) return false;
                auto* arrow = lookup([&](QQuickItem* element) {
                    return element->property("accentButton").isValid()
                        && element->property("toolTipTitle").toString().contains("乐器")
                        && element->width() <= 40 && element->isEnabled();
                });
                if (!arrow) {
                    arrow = lookup([&](QQuickItem* element) {
                        if (!element->property("accentButton").isValid() || !element->isEnabled()) return false;
                        const auto point = element->mapToScene(element->boundingRect().center());
                        return point.x() > view->width() * 0.52 && point.x() < view->width() * 0.56
                            && point.y() > view->height() * 0.4 && point.y() < view->height() * 0.6;
                    });
                }
                if (!arrow) return false;
                report["arrow"] = arrow->property("toolTipTitle").toString();
                return clickItem(arrow);
            };
            auto field = [&](int col) {
                return lookup([&](QQuickItem* node) {
                    return node->property("navigationColumn").isValid()
                           && node->property("navigationColumn").toInt() == col && node->property("info").isValid();
                });
            };
            auto enter = [&](int col, const QString& value) {
                auto* target = field(col);
                if (!target || !view) return false;
                const QPointF pos = target->mapToScene(QPointF(target->width() / 2, target->height() - 12));
                const auto global = view->mapToGlobal(pos.toPoint());
                for (auto type : {QEvent::MouseButtonPress, QEvent::MouseButtonRelease}) {
                    QMouseEvent event(type, pos, global, Qt::LeftButton, type == QEvent::MouseButtonPress
                                      ? Qt::LeftButton : Qt::NoButton, Qt::NoModifier);
                    QCoreApplication::sendEvent(view, &event);
                }
                pump(120);
                QKeyEvent select(QEvent::KeyPress, Qt::Key_A, Qt::ControlModifier);
                QCoreApplication::sendEvent(view, &select);
                QKeyEvent assign(QEvent::KeyPress, Qt::Key_unknown, Qt::NoModifier, value);
                QCoreApplication::sendEvent(view, &assign);
                pump(140);
                report[QString("field%1").arg(col)] = target->property("info").toString();
                return target->property("info").toString() == value;
            };
            checks["wizard"] = view && interactive() && interactive()->isOpened(wizard).val && !m_hasScore;
            checks["initial"] = button("下一步") && !button("下一步")->isEnabled() && button("完成") && !button("完成")->isEnabled();
            checks["flute"] = add("长笛") && button("下一步") && button("下一步")->isEnabled();
            checks["oboe"] = add("双簧管");
            if (view) view->grabWindow().save(outDir + "/instruments.png");
            checks["next"] = clickItem(button("下一步")) && field(0);
            const QString title = QStringLiteral("排练 7 · L'été");
            checks["title"] = enter(0, title);
            checks["composer"] = enter(1, "Dvořák");
            if (view) view->grabWindow().save(outDir + "/information.png");
            auto* back = button("返回");
            if (!back) back = button("上一步");
            checks["back"] = clickItem(back) && button("下一步");
            checks["retain"] = clickItem(button("下一步")) && field(0) && field(0)->property("info").toString() == title;
            writeAtomic(outDir + "/wizard_fields.json", QJsonDocument(checks).toJson());
            if (checks["flute"].toBool() && checks["title"].toBool() && checks["retain"].toBool()) {
                checks["finish"] = clickItem(button("完成"));
                for (int i = 0; i < 100 && !m_hasScore; ++i) pump(90);
                pump(500);
                checks["created"] = m_hasScore && !interactive()->isOpened(wizard).val && m_partsList.size() == 2;
                checks["save"] = m_hasScore && projectFilesController() && projectFilesController()->saveProject(
                    muse::io::path_t(path)) && QFileInfo(path).size() > 5000;
            } else if (view) {
                clickItem(button("取消"));
            }
        } else {
            auto project = globalContext()->currentProject();
            checks["reopen"] = project && QFileInfo(project->path().toQString()) == QFileInfo(path)
                && m_hasScore && !project->needSave().val && m_partsList.size() == 2;
        }
        refreshScoreState();
        report["song"] = m_scoreTitle;
        report["measures"] = m_measureCount;
        report["created_parts"] = QJsonArray::fromVariantList(m_partsList);
        if (m_hasScore) {
            checks["xml"] = QFile::copy(exportCurrentScoreTempXml(), outDir + (reopen ? "/reopened.musicxml" : "/created.musicxml"));
            grabPng(reopen ? "reopened.png" : "created.png");
        }
        report["checks"] = checks;
        writeAtomic(outDir + (reopen ? "/reopened.json" : "/created.json"), QJsonDocument(report).toJson());
        QTimer::singleShot(300, qApp, &QCoreApplication::quit);
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_DIALOGS")
        && QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
        QCoreApplication::setAttribute(Qt::AA_DontUseNativeDialogs);
        const auto arguments = QCoreApplication::arguments();
        const QString child = qEnvironmentVariable("GM_QA_DIALOG_CHILD");
        auto* window = findMainQQuickWindow();
        auto escapeWindow = [&](QWindow* target) {
            QPointer<QWindow> guard(target);
            for (const auto type : {QEvent::KeyPress, QEvent::KeyRelease}) {
                if (!guard) break;
                QKeyEvent escape(type, Qt::Key_Escape, Qt::NoModifier);
                QCoreApplication::sendEvent(guard, &escape);
            }
        };
        auto modal = [&](const QString& id, const QString& action, const char* address) {
            bool seen = false;
            QTimer driver;
            int ticks = 0;
            driver.setInterval(120);
            auto isOpen = [&]() {return interactive() && interactive()->isOpened(Uri(address)).val;};
            connect(&driver, &QTimer::timeout, this, [&]() {
                ++ticks;
                if (ticks < 3) return;
                if (isOpen()) seen = true;
                for (QWindow* candidate : QGuiApplication::topLevelWindows()) {
                    if (!candidate || !candidate->isVisible() || candidate->width() < 160 || candidate->height() < 100) continue;
                    if (candidate == window && !action.isEmpty()) continue;
                    if (!seen && ticks < 20) continue;
                    if (candidate->transientParent() == nullptr && candidate->modality() == Qt::NonModal) continue;
                    report[id + "_title"] = candidate->title();
                    if (auto* quick = qobject_cast<QQuickWindow*>(candidate)) {
                        if (!report.contains(id + "_image")) report[id + "_image"] = quick->grabWindow().save(outDir + "/" + id + ".png");
                        if (id == "export" && !report.contains("selection_exercised")) {
                            report["selection_exercised"] = true;
                            auto findButton = [&](const QString& name) {
                                std::function<QQuickItem*(QQuickItem*)> visit = [&](QQuickItem* node) -> QQuickItem* {
                                    if (node->isVisible() && node->property("accentButton").isValid()
                                        && node->property("text").toString() == name) return node;
                                    for (auto* child : node->childItems()) if (auto* item = visit(child)) return item;
                                    return nullptr;
                                };
                                return visit(quick->contentItem());
                            };
                            auto* button = findButton("导出…");
                            report["export_active"] = button && button->isEnabled();
                            report["label_color"] = button ? button->property("defaultLabelColor").toString() : QString();
                            report["clear_export"] = clickItem(findButton("清除所选")) && button && !button->isEnabled();
                            report["select_export"] = clickItem(findButton("全选")) && button && button->isEnabled();
                            quick->grabWindow().save(outDir + "/select_all.png");
                        }
                    }
                    if (ticks < 9) escapeWindow(candidate);
                    else candidate->close();
                    return;
                }
            });
            driver.start();
            const bool clicked = action.isEmpty() || click(action);
            for (int i = 0; i < 55 && (!seen || isOpen()); ++i) pump(80);
            driver.stop();
            report[id + "_seen"] = seen;
            report[id + "_closed"] = !isOpen();
            pump(250);
            return clicked && seen && !isOpen() && report.contains(id + "_title");
        };
        if (!child.isEmpty() || arguments.size() > 1) {
            const QString key = child.isEmpty() ? "unplanned" : child;
            report["arguments"] = QJsonArray::fromStringList(arguments);
            if (key == "new") {
                report["wizard"] = modal("wizard", {}, "musescore://project/newscore");
            } else {
                const auto current = globalContext()->currentProject();
                report["file"] = current ? current->path().toQString() : QString();
                report["parts"] = m_partsList.size();
                if (current && current->needSave().val && projectFilesController()) {
                    report["saved"] = projectFilesController()->saveProject(muse::io::path_t(outDir + "/" + key + ".mscz"));
                }
            }
            writeAtomic(outDir + "/" + key + ".json", QJsonDocument(report).toJson());
            QTimer::singleShot(300, qApp, &QCoreApplication::quit);
            return;
        }
        QJsonObject checks;
        if (window && m_hasScore) {
            window->setVisibility(QWindow::Windowed);
            pump(200);
            window->setGeometry(-14000, -14000, 1050, 700);
            pump(350);
            auto choose = [&](const QString& button, const QString& path) {
                QTimer driver;
                driver.setInterval(120);
                bool handled = false;
                int attempts = 0;
                connect(&driver, &QTimer::timeout, this, [&]() {
                    for (auto* w : QApplication::topLevelWidgets()) {
                        auto* dialog = qobject_cast<QFileDialog*>(w);
                        if (!dialog || !dialog->isVisible()) continue;
                        ++attempts;
                        report[button + "_file_title"] = dialog->windowTitle();
                        if (path.isEmpty() || attempts > 15) {
                            handled = path.isEmpty();
                            dialog->reject();
                        } else if (attempts == 1) {
                            dialog->setDirectory(QFileInfo(path).absolutePath());
                        } else if (attempts == 4) {
                            if (auto* input = dialog->findChild<QLineEdit*>("fileNameEdit")) {
                                input->setFocus();
                                input->selectAll();
                                input->insert(QFileInfo(path).fileName());
                            }
                        } else if (attempts == 6) {
                            const auto files = dialog->selectedFiles();
                            report[button + "_path"] = QJsonArray::fromStringList(files);
                            handled = files.size() == 1 && QFileInfo(files.first()) == QFileInfo(path);
                            if (handled) static_cast<QDialog*>(dialog)->accept();
                            else dialog->reject();
                        }
                        return;
                    }
                });
                driver.start();
                const bool clicked = click(button);
                for (int i = 0; i < 40 && !handled; ++i) pump(80);
                driver.stop();
                pump(200);
                return clicked && handled;
            };
            auto waitChild = [&](const QString& id) {
                for (int i = 0; i < 280 && !QFileInfo::exists(outDir + "/" + id + ".json"); ++i) pump(100);
                qunsetenv("GM_QA_DIALOG_CHILD");
                pump(550);
                return QFileInfo(outDir + "/" + id + ".json").size() > 0;
            };
            if (qEnvironmentVariableIsSet("GM_QA_REPAIR")) {
                checks["repair_cancel"] = click("recentButton") && choose("repairOpen", {});
                const bool wrong = click("recentButton") && choose("repairOpen", outDir + "/Wrong.xml");
                for (int i = 0; i < 210 && m_sidecarError.isEmpty(); ++i) pump(100);
                report["repair_error"] = m_sidecarError;
                checks["reject_bad"] = wrong && !m_sidecarBusy && !m_sidecarError.isEmpty()
                                       && QDir(userExportsDir()).entryList({"*_repaired.musicxml"}, QDir::Files).isEmpty();
                qputenv("GM_QA_DIALOG_CHILD", "repair");
                const bool selected = click("recentButton") && choose("repairOpen", outDir + "/弦乐 #2.musicxml");
                checks["repair_open"] = selected && waitChild("repair") && m_sidecarError.isEmpty() && !m_sidecarBusy;
                qunsetenv("GM_QA_DIALOG_CHILD");
                report["repair_final_error"] = m_sidecarError;
                report["repair_final_message"] = m_sidecarMessage;
                if (auto* feedback = itemByName("workspaceMessage")) {
                    report["repair_displayed"] = feedback->property("text").toString();
                }
                checks["intact"] = m_hasScore && !m_scoreModified && window->isVisible() && m_measureCount == 49;
                report["dialogs"] = checks;
                writeAtomic(outDir + "/dialogs.json", QJsonDocument(report).toJson());
                QTimer::singleShot(280, qApp, &QCoreApplication::quit);
                return;
            }
            checks["open_cancel"] = choose("openScore", {});
            checks["repair_cancel"] = click("recentButton") && choose("repairOpen", {});
            checks["parts"] = click("compactMenu") && modal("parts", "menuParts", "musescore://notation/parts");
            checks["export"] = click("compactMenu") && modal("export", "menuExport", "musescore://project/export");
            checks["palette"] = click("compactMenu") && click("menuPalette") && itemByName("palettesPanel")
                               && click("compactMenu") && click("menuPalette") && !itemByName("palettesPanel");
            checks["mixer"] = click("compactMenu") && click("menuMixer") && itemByName("mixerPanel")
                             && click("compactMenu") && click("menuMixer") && !itemByName("mixerPanel");
            writeAtomic(outDir + "/before_open.json", QJsonDocument(checks).toJson());
            qputenv("GM_QA_DIALOG_CHILD", "open");
            const bool didOpen = click("compactMenu") && choose("menuOpen", outDir + "/节日 & Suite.mscz");
            checks["open_selected"] = didOpen && waitChild("open");
            qunsetenv("GM_QA_DIALOG_CHILD");
            qputenv("GM_QA_DIALOG_CHILD", "recent");
            recordRecentScore(outDir + "/Rehearsal.mscz", "Rehearsal");
            checks["recent"] = click("recentButton") && click("recentEntry") && waitChild("recent");
            qunsetenv("GM_QA_DIALOG_CHILD");
            window->setGeometry(-16000,-16000,1920,1080);
            pump(400);
            checks["wide_parts"] = modal("wide_parts", "nativeParts", "musescore://notation/parts");
            checks["wide_export"] = modal("wide_export", "exportScore", "musescore://project/export");
            window->setGeometry(-13000,-13000,1050,700);
            pump(460);
            writeAtomic(outDir + "/before_new.json", QJsonDocument(checks).toJson());
            qputenv("GM_QA_DIALOG_CHILD", "new");
            checks["new"] = click("compactMenu") && click("menuNew") && waitChild("new");
            qunsetenv("GM_QA_DIALOG_CHILD");
            checks["intact"] = m_hasScore && !m_scoreModified && window->isVisible() && m_measureCount == 49;
        }
        report["dialogs"] = checks;
        writeAtomic(outDir + "/dialogs.json", QJsonDocument(report).toJson());
        QTimer::singleShot(280, qApp, &QCoreApplication::quit);
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_RESULT_PORT")
        && QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
        const int port = qEnvironmentVariableIntValue("GM_QA_RESULT_PORT");
        if (port < 1024 || port > 65535) {
            QTimer::singleShot(0, qApp, &QCoreApplication::quit);
            return;
        }
        sharedSidecar().port = port;
        const auto base = QStringLiteral("/api/jobs/demo/file/");
        const QString imagePath = userExportsDir() + "/preview.png";
        const QString scorePath = userExportsDir() + "/merged_broken.musicxml";
        QJsonObject checks;
        m_sidecarError.clear();
        downloadSidecarArtifactAndOpen({}, "merged_broken.musicxml", true);
        checks["xml"] = readableScoreXml("<score-partwise><part><measure/></part></score-partwise>")
            && !readableScoreXml("<score-partwise><part><measure/>")
            && !readableScoreXml("<score-partwise/>") && !readableScoreXml("<html/>");
        checks["missing"] = !m_sidecarBusy && !m_sidecarError.isEmpty() && !QFileInfo::exists(scorePath);
        m_sidecarError.clear();
        m_sidecarMessage = "pending";
        downloadSidecarArtifactAndOpen(base + "failed.musicxml", "merged_broken.musicxml", true);
        checks["pending"] = m_sidecarBusy;
        for (int i = 0; i < 60 && m_sidecarError.isEmpty(); ++i) pump(50);
        checks["failed"] = !m_sidecarBusy && !m_sidecarError.isEmpty() && m_sidecarMessage.isEmpty() && !QFileInfo::exists(scorePath);
        m_sidecarError.clear();
        downloadSidecarArtifactAndOpen(base + "broken.png", "preview.png", false);
        for (int i = 0; i < 60 && m_sidecarError.isEmpty() && m_jianpuPreviewPath.isEmpty(); ++i) pump(50);
        checks["invalid"] = !m_sidecarError.isEmpty() && m_jianpuPreviewPath.isEmpty() && !QFileInfo::exists(imagePath);
        m_sidecarError.clear();
        m_jianpuPreviewPath.clear();
        downloadSidecarArtifactAndOpen(base + "ok.png", "preview.png", false);
        for (int i = 0; i < 60 && m_jianpuPreviewPath.isEmpty() && m_sidecarError.isEmpty(); ++i) pump(50);
        checks["preview"] = m_sidecarError.isEmpty() && QFileInfo(QUrl(m_jianpuPreviewPath).toLocalFile()) == QFileInfo(imagePath)
                            && QImage(imagePath).size() == QSize(320, 160);
        report["checks"] = checks;
        writeAtomic(outDir + "/results.json", QJsonDocument(report).toJson());
        QTimer::singleShot(300, qApp, &QCoreApplication::quit);
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_SINGLE_PIN")
        && QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
        const int port = qEnvironmentVariableIntValue("GM_QA_SINGLE_PIN");
        if (port < 1024 || port > 65535) {
            QTimer::singleShot(0, qApp, &QCoreApplication::quit);
            return;
        }
        auto* window = findMainQQuickWindow();
        if (window) {
            window->setVisibility(QWindow::Windowed);
            pump(150);
            window->setGeometry(-16000, -16000, 1050, 700);
            pump(150);
        }
        auto exportSnapshotTo = [&](const QString& fname) -> bool {
            const QString tmp = exportMasterScoreTempXml();
            if (tmp.isEmpty()) return false;
            QFile f(tmp);
            QByteArray bytes;
            if (f.open(QIODevice::ReadOnly)) bytes = f.readAll();
            QFile::remove(tmp);
            return !bytes.isEmpty() && writeAtomic(outDir + QStringLiteral("/") + fname, bytes);
        };
        // Child window spawned by Save-as-Copy openScoreFile(reviewed_score_*.musicxml): verify reopened copy XML & review.json!
        if (QCoreApplication::arguments().size() > 1
            && QFileInfo(QCoreApplication::arguments().last()).fileName().startsWith(QStringLiteral("reviewed_score_"))) {
            pump(250);
            QJsonObject childRep;
            childRep[QStringLiteral("opened")] = QCoreApplication::arguments().last();
            childRep[QStringLiteral("scan_checks_count")] = m_scanChecks.size();
            childRep[QStringLiteral("parts_count")] = m_partsList.size();
            childRep[QStringLiteral("reopened_export")] = exportSnapshotTo(QStringLiteral("copy_reopened_export.musicxml"));
            writeAtomic(outDir + QStringLiteral("/copy_reopened.json"), QJsonDocument(childRep).toJson(QJsonDocument::Indented));
            QTimer::singleShot(150, qApp, &QCoreApplication::quit);
            QTimer::singleShot(1500, this, []() { std::_Exit(0); });
            return;
        }
        // Attach sharedSidecar() to the local test HTTP server without touching production ensureSidecarRunning().
        auto& ss = sharedSidecar();
        stopSharedSidecar();
        auto* dummyProc = new QProcess(qApp);
        dummyProc->setStandardInputFile(QProcess::nullDevice());
        dummyProc->setStandardOutputFile(QProcess::nullDevice());
        dummyProc->setStandardErrorFile(QProcess::nullDevice());
#ifdef Q_OS_WIN
        dummyProc->start(QStringLiteral("ping.exe"), { QStringLiteral("-n"), QStringLiteral("60"), QStringLiteral("127.0.0.1") });
#else
        dummyProc->start(QStringLiteral("/bin/sleep"), { QStringLiteral("60") });
#endif
        dummyProc->waitForStarted(2000);
        ss.proc = dummyProc;
        ss.port = port;
        ss.session = QStringLiteral("qa_b12");

        auto setServerMode = [&](const QString& mode) {
            QNetworkRequest req{ QUrl(QStringLiteral("http://127.0.0.1:%1/qa/mode?m=%2").arg(port).arg(mode)) };
            QNetworkReply* r = m_nam->get(req);
            QEventLoop ev;
            QObject::connect(r, &QNetworkReply::finished, &ev, &QEventLoop::quit);
            QTimer::singleShot(3000, &ev, &QEventLoop::quit);
            ev.exec();
            r->deleteLater();
        };
        auto waitNotBusy = [&]() {
            for (int i = 0; i < 200 && m_sidecarBusy; ++i) pump(40);
            pump(120);
        };

        QJsonObject checks;
        checks["loaded_score"] = m_hasScore && m_partsList.size() == 2;
        checks["initial_export"] = exportSnapshotTo(QStringLiteral("initial_export.musicxml"));

        // B12-11: Load REAL scan_review_checks() output from seed_checks.json (zero hand-crafted check maps!)
        QVariantList seedChecks;
        {
            QFile sf(outDir + QStringLiteral("/seed_checks.json"));
            if (sf.open(QIODevice::ReadOnly)) {
                const QJsonDocument sdoc = QJsonDocument::fromJson(sf.readAll());
                if (sdoc.isArray()) seedChecks = sdoc.array().toVariantList();
            }
        }
        checks["seed_checks_loaded"] = (seedChecks.size() == 3)
            && !seedChecks[0].toMap().value(QStringLiteral("marker")).toString().isEmpty();
        m_scanChecks = seedChecks;
        m_preferSaveAsCopy = false;

        // 1. B12-04 & B12-10: Reject untargeted, missing-targeted with valid counts, negative, float, >1, and remaining<0!
        auto expectFaultRejected = [&](const QString& modeName) -> bool {
            setServerMode(modeName);
            m_sidecarError.clear();
            runStripSingleOmrUncertainOnCurrent(0, true);
            waitNotBusy();
            return !m_sidecarError.isEmpty() && m_scanChecks.size() == 3;
        };
        checks["b12_04_reject_untargeted"] = expectFaultRejected(QStringLiteral("legacy_untargeted"));
        checks["b12_04_reject_missing_targeted"] = expectFaultRejected(QStringLiteral("missing_targeted_valid_count"));
        checks["b12_04_reject_neg_count"] = expectFaultRejected(QStringLiteral("bad_count_neg"));
        checks["b12_04_reject_float_count"] = expectFaultRejected(QStringLiteral("bad_count_float"));
        checks["b12_04_reject_gt1_count"] = expectFaultRejected(QStringLiteral("bad_count_gt1"));
        checks["b12_10_reject_remaining_neg"] = expectFaultRejected(QStringLiteral("bad_remaining_neg"));

        // 2. B12-05: Miss with removed=0 & remaining=2 MUST abort in BOTH in-place and Save-as-Copy modes
        checks["b12_05_reject_miss_inplace"] = expectFaultRejected(QStringLiteral("miss_remaining"));
        m_preferSaveAsCopy = true;
        checks["b12_05_reject_miss_copy"] = expectFaultRejected(QStringLiteral("miss_remaining"));
        m_preferSaveAsCopy = false;

        // 2b. B12-01: Explicit blank / whitespace / null marker MUST abort locally before HTTP!
        auto expectLocalMarkerReject = [&](const QVariant& badMarker) -> bool {
            QVariantList bad = seedChecks;
            QVariantMap bm = bad[0].toMap();
            bm.insert(QStringLiteral("marker"), badMarker);
            bad[0] = bm;
            m_scanChecks = bad;
            setServerMode(QStringLiteral("real"));
            m_sidecarError.clear();
            runStripSingleOmrUncertainOnCurrent(0, true);
            waitNotBusy();
            const bool ok = !m_sidecarError.isEmpty() && m_scanChecks.size() == 3;
            m_scanChecks = seedChecks;
            return ok;
        };
        checks["b12_01_native_reject_empty_marker"] = expectLocalMarkerReject(QStringLiteral(""));
        checks["b12_01_native_reject_ws_marker"] = expectLocalMarkerReject(QStringLiteral("   \t  "));
        checks["b12_01_native_reject_null_marker"] = expectLocalMarkerReject(QVariant());

        // 2c. B12-R4-02 & B12-R5-04: Establish valid locateScanCheck environment FIRST (non-vacuous precheck!),
        // verify consistent check locates cleanly, THEN assert conflicting bar=1 vs bar_position=2 aborts BOTH locate & confirm!
        {
            const QString dummyScanPng = outDir + QStringLiteral("/dummy_scan.png");
            QImage dummyImg(400, 600, QImage::Format_RGB32);
            dummyImg.fill(Qt::white);
            dummyImg.save(dummyScanPng);
            const QString projPath = (globalContext() && globalContext()->currentProject())
                ? globalContext()->currentProject()->path().toQString()
                : QString();
            m_omrComparePages = QVariantList{ QUrl::fromLocalFile(dummyScanPng).toString() };
            m_omrPageStarts = QVariantList{ 1 };
            m_omrOriginalMeasureCount = m_measureCount;
            m_lastOmrOutputPath = projPath;
            m_scanChecks = seedChecks;
            const bool locValidPrecheck = locateScanCheck(0, 800, 600);
            checks["b12_r5_04_valid_locate_precheck"] = locValidPrecheck;

            QVariantList conflictChecks = seedChecks;
            QVariantMap cm = conflictChecks[0].toMap();
            cm.insert(QStringLiteral("bar"), 1);
            cm.insert(QStringLiteral("bar_position"), 2);
            conflictChecks[0] = cm;
            m_scanChecks = conflictChecks;
            setServerMode(QStringLiteral("real"));
            m_sidecarError.clear();
            const bool locConflict = locateScanCheck(0, 800, 600);
            runStripSingleOmrUncertainOnCurrent(0, true);
            waitNotBusy();
            checks["b12_r4_02_reject_bar_conflict"] = locValidPrecheck && !locConflict && !m_sidecarError.isEmpty() && m_scanChecks.size() == 3;
            m_scanChecks = seedChecks;
        }

        // 3. B12-07: Non-existent part_name MUST abort locally; legitimate part whose longName differs from partName MUST succeed!
        QVariantList badPartChecks = seedChecks;
        if (!badPartChecks.isEmpty()) {
            QVariantMap badMap = badPartChecks[0].toMap();
            badMap.insert(QStringLiteral("part_name"), QStringLiteral("Tuba"));
            badPartChecks[0] = badMap;
        }
        m_scanChecks = badPartChecks;
        setServerMode(QStringLiteral("real"));
        m_sidecarError.clear();
        runStripSingleOmrUncertainOnCurrent(0, true);
        waitNotBusy();
        checks["b12_07_reject_missing_part"] = !m_sidecarError.isEmpty() && m_scanChecks.size() == 3;
        m_scanChecks = seedChecks;

        // B12-07: Verify part whose MuseScore longName converts Bb -> B♭ (real orchestral Horn in Bb -> Horn in B♭)
        // confirms cleanly with HTTP 200 AND stays resolvable on subsequent confirms after in-place reload!
        if (auto master0 = globalContext() ? globalContext()->currentMasterNotation() : nullptr) {
            if (master0->notation() && master0->notation()->elements() && master0->notation()->elements()->msScore()) {
                auto* s0 = master0->notation()->elements()->msScore();
                if (!s0->parts().empty() && s0->parts()[0]) {
                    s0->parts()[0]->setLongName(u"Horn in B♭");
                }
            }
        }

        // B12-12: Verify buildInPlaceXmlSnapshot UNCONDITIONALLY rejects empty XML (even with hasScanChecks=true!) AND truncated XML!
        {
            InPlaceUndoSnapshot badSnap;
            const QByteArray truncXml("<score-partwise version=\"4.0\"><part id=\"P1\"><measure number=\"1\">");
            QList<QPair<int, QVariant>> dummyRemoved;
            dummyRemoved.append({ 0, seedChecks[0] });
            const int undoSzBefore = static_cast<int>(sharedInPlaceUndo().size());
            const int revBefore = m_scoreRevision;
            checks["b12_12_reject_truncated_snap"] = !buildInPlaceXmlSnapshot(badSnap, QByteArray(), QStringLiteral("empty_with_checks"), 1, 0, dummyRemoved, true, sharedScanSessionToken())
                && !buildInPlaceXmlSnapshot(badSnap, truncXml, QStringLiteral("bad"), 1, 0, dummyRemoved, true, sharedScanSessionToken())
                && !applyMusicXmlBytesInPlace(truncXml, QStringLiteral("bad"), true)
                && static_cast<int>(sharedInPlaceUndo().size()) == undoSzBefore
                && m_scoreRevision == revBefore;
        }

        // 4. Real in-place single-pin confirm + B12-08 undo/redo + B12-R3-02 unrelated dismissal non-resurrection!
        QVariantMap normalCheck;
        normalCheck.insert(QStringLiteral("bar"), 1);
        normalCheck.insert(QStringLiteral("number"), QStringLiteral("1"));
        normalCheck.insert(QStringLiteral("part_index"), 0);
        normalCheck.insert(QStringLiteral("part_name"), seedChecks[0].toMap().value(QStringLiteral("part_name")));
        normalCheck.insert(QStringLiteral("kind"), QStringLiteral("duration_mismatch"));
        QVariantList checksWithNormal = seedChecks;
        checksWithNormal.append(normalCheck);
        m_scanChecks = checksWithNormal;

        setServerMode(QStringLiteral("real"));
        m_sidecarError.clear();
        runStripSingleOmrUncertainOnCurrent(0, true);
        waitNotBusy();
        checks["inplace_ok"] = m_sidecarError.isEmpty() && m_scanChecks.size() == 3;
        checks["inplace_export"] = exportSnapshotTo(QStringLiteral("after_inplace.musicxml"));

        // B12-R3-02: Independently dismiss the normal check AFTER in-place confirm, then Undo -> MUST NOT resurrect dismissed normal check!
        const bool dismissedNormal = dismissScanCheck(2);
        checks["b12_r3_02_dismiss_normal"] = dismissedNormal && m_scanChecks.size() == 2;

        undo();
        pump(250);
        bool hasNormalAfterUndo = false;
        for (const QVariant& cv : m_scanChecks) {
            if (cv.toMap().value(QStringLiteral("kind")).toString() == QStringLiteral("duration_mismatch")) hasNormalAfterUndo = true;
        }
        checks["b12_08_undo_checks"] = (m_scanChecks.size() == 3) && !hasNormalAfterUndo;
        checks["b12_08_undo_export"] = exportSnapshotTo(QStringLiteral("after_undo.musicxml"));

        redo();
        pump(250);
        checks["b12_08_redo_checks"] = m_scanChecks.size() == 2;
        checks["b12_08_redo_export"] = exportSnapshotTo(QStringLiteral("after_redo.musicxml"));

        // Undo back to 3 uncertain markers for Save-as-Copy & unrelated in-place tests
        undo();
        pump(250);
        checks["restored_for_copy"] = m_scanChecks.size() == 3;

        // B12-R3-02 part 2: Unrelated in-place XML edit -> dismiss normal check -> undo unrelated edit -> normal check stays dismissed!
        {
            QVariantList withNorm2 = m_scanChecks;
            withNorm2.append(normalCheck);
            m_scanChecks = withNorm2;
            const QString tmpXmlP = exportMasterScoreTempXml();
            QByteArray validSnapBytes;
            if (!tmpXmlP.isEmpty()) {
                QFile vf(tmpXmlP);
                if (vf.open(QIODevice::ReadOnly)) validSnapBytes = vf.readAll();
                QFile::remove(tmpXmlP);
            }
            const bool unrelatedOk = applyMusicXmlBytesInPlace(validSnapBytes, QStringLiteral("Unrelated Edit"), true);
            pump(180);
            const bool dim2 = dismissScanCheck(3);
            undo();
            pump(220);
            bool resurrected = false;
            for (const QVariant& cv : m_scanChecks) {
                if (cv.toMap().value(QStringLiteral("kind")).toString() == QStringLiteral("duration_mismatch")) resurrected = true;
            }
            checks["b12_r3_02_unrelated_no_resurrect"] = unrelatedOk && dim2 && !resurrected && (m_scanChecks.size() == 3);
        }

        // 5. Real Save-as-Copy isolation: original m_scanChecks untouched, copy XML & review.json written & reopened in child!
        m_preferSaveAsCopy = true;
        setServerMode(QStringLiteral("real"));
        m_sidecarError.clear();
        runStripSingleOmrUncertainOnCurrent(0, true);
        waitNotBusy();
        for (int i = 0; i < 200 && !QFileInfo::exists(outDir + QStringLiteral("/copy_reopened.json")); ++i) pump(100);
        checks["copy_orig_preserved"] = m_sidecarError.isEmpty() && m_scanChecks.size() == 3;
        checks["copy_reopened_child"] = QFileInfo(outDir + QStringLiteral("/copy_reopened.json")).size() > 0;

        // 6. B12-05 & B12-08: Zero-XML (removed=0, remaining=0) — Save-as-Copy aborts;
        //    AND interleaved [native edit -> session confirm -> Ctrl+Z (session FIRST!) -> Ctrl+Z (native!) -> Ctrl+Y (native!) -> Ctrl+Y (session!)];
        //    AND branching [native edit -> Ctrl+Z (undo native) -> session confirm -> native redo truncated, Ctrl+Y cannot resurrect native edit]!
        checks["b12_05_zero_xml_copy_reject"] = expectFaultRejected(QStringLiteral("zero_xml"));

        m_preferSaveAsCopy = false;
        auto curNativeIdx = [&]() -> int {
            auto n = globalContext() ? globalContext()->currentNotation() : nullptr;
            return (n && n->undoStack()) ? static_cast<int>(n->undoStack()->currentStateIndex()) : -1;
        };
        const int idxBeforeNative = curNativeIdx();
        const bool madeNativeEdit = applyIntervalTranspose(QStringLiteral("M2"), QString(), -1, true);
        pump(200);
        const int idxAfterNative = curNativeIdx();
        checks["b12_08_native_edit_pushed"] = madeNativeEdit && (idxAfterNative > idxBeforeNative);

        setServerMode(QStringLiteral("zero_xml"));
        m_sidecarError.clear();
        runStripSingleOmrUncertainOnCurrent(0, true);
        waitNotBusy();
        checks["b12_08_session_clear"] = m_sidecarError.isEmpty() && m_scanChecks.size() == 2 && curNativeIdx() == idxAfterNative;
        // B12-R4-01: When session confirm sits atop a native undo state, preferControllerUndo MUST be true even while nativeCanUndo is true!
        checks["b12_r4_01_prefer_ctrl_undo_over_native"] = m_nativeCanUndo && m_preferControllerUndo && !m_preferControllerRedo;

        // First global action://undo MUST undo the session-only pin confirmation FIRST via ApplicationActionController::doGlobalUndo!
        if (dispatcher()) dispatcher()->dispatch("action://undo");
        pump(180);
        checks["b12_08_interleaved_undo1_session"] = (m_scanChecks.size() == 3) && (curNativeIdx() == idxAfterNative);
        // After undoing session confirm, native edit is on top for undo (preferControllerUndo=false), while session redo is on top for redo (preferControllerRedo=true)!
        checks["b12_r4_01_prefer_ctrl_redo_after_undo"] = m_nativeCanUndo && !m_preferControllerUndo && m_preferControllerRedo;

        // Second global action://undo delegates to native undo!
        if (dispatcher()) dispatcher()->dispatch("action://undo");
        pump(180);
        checks["b12_08_interleaved_undo2_native"] = (m_scanChecks.size() == 3) && (curNativeIdx() == idxBeforeNative);
        // Now native redo is on top (preferControllerRedo=false) because native edit must redo BEFORE session confirm!
        checks["b12_r4_01_native_redo_before_session"] = m_nativeCanRedo && !m_preferControllerRedo;

        // B12-R5-02: Trigger NATIVE action://notation/redo directly (bypassing controller::redo!) to stack top —
        // undoRedoNotification() MUST protect sharedInPlaceRedo() so pending session confirm is NOT wiped!
        if (dispatcher()) dispatcher()->dispatch("action://notation/redo");
        pump(180);
        checks["b12_08_interleaved_redo1_native"] = (m_scanChecks.size() == 3) && (curNativeIdx() == idxAfterNative);
        // Now session confirm redo MUST still be preserved on top (preferControllerRedo=true)!
        checks["b12_r4_01_session_redo_top_after_native"] = !m_nativeCanRedo && m_preferControllerRedo;

        // Second global action://redo MUST redo the session-only pin confirmation via ApplicationActionController::doGlobalRedo!
        if (dispatcher()) dispatcher()->dispatch("action://redo");
        pump(180);
        checks["b12_08_interleaved_redo2_session"] = (m_scanChecks.size() == 2) && (curNativeIdx() == idxAfterNative);

        // B12-R6-01: Verify sibling controller (e.g. TitleBar/QuickBar) calling undo()/redo() delegates to scanOwner
        // and NEVER overwrites m_scanChecks with a stale copy via broadcastStateToAllInstances!
        {
            GracefulMelodyController* sibling = nullptr;
            for (auto* inst : activeInstances()) {
                if (inst && inst != this && inst->hasScore()) {
                    sibling = inst;
                    break;
                }
            }
            if (sibling) {
                sibling->undo();
                pump(150);
                const bool sibUndoOk = (m_scanChecks.size() == 3) && (sibling->scanChecks().size() == 3) && (curNativeIdx() == idxAfterNative);
                sibling->redo();
                pump(150);
                const bool sibRedoOk = (m_scanChecks.size() == 2) && (sibling->scanChecks().size() == 2) && (curNativeIdx() == idxAfterNative);
                checks["b12_r6_01_sibling_undo_redo_sync"] = sibUndoOk && sibRedoOk;
            } else {
                checks["b12_r6_01_sibling_undo_redo_sync"] = false;
            }
        }

        // B12-R6-02: Native edit A (idx=1) -> session S (nativeStateIdx=1) -> History jump back to idx=0
        // -> new native edit B reuses idx=1 -> stale S MUST be pruned so global Undo undoes B (NOT S)!
        {
            auto curNot = globalContext() ? globalContext()->currentNotation() : nullptr;
            bool jumpedToBefore = false;
            if (curNot && curNot->undoStack()) {
                curNot->undoStack()->undoRedoToIndex(static_cast<size_t>(idxBeforeNative), nullptr);
                pump(150);
                jumpedToBefore = (curNativeIdx() == idxBeforeNative);
            }
            const bool madeEditB = applyIntervalTranspose(QStringLiteral("m3"), QString(), -1, true);
            pump(180);
            const int idxAfterEditB = curNativeIdx();
            const bool sPrunedOnReuse = jumpedToBefore && madeEditB && (idxAfterEditB == idxAfterNative) && !m_preferControllerUndo;
            if (dispatcher()) dispatcher()->dispatch("action://undo");
            pump(180);
            // Global Undo MUST have undone edit B (native index back to idxBeforeNative) and left m_scanChecks untouched (size 2)!
            checks["b12_r6_02_history_jump_index_reuse"] = sPrunedOnReuse && (curNativeIdx() == idxBeforeNative) && (m_scanChecks.size() == 2);
            // Restore m_scanChecks to 3 for branching truncation test below
            m_scanChecks = seedChecks;
        }

        // B12-08 & B12-R6-05 Branching test: native canRedo==true (edit B in redo) -> new session confirm MUST truncate native redo
        // AND notify stackChanged() so undoRedoActionCount() immediately reflects the dropped redo branch!
        auto curActionCount = [&]() -> int {
            auto n = globalContext() ? globalContext()->currentNotation() : nullptr;
            return (n && n->undoStack()) ? static_cast<int>(n->undoStack()->undoRedoActionCount()) : -1;
        };
        const bool hadNativeRedoBeforeBranch = m_nativeCanRedo && (curNativeIdx() == idxBeforeNative);
        const int actionCountBeforeTrunc = curActionCount();
        int stackNotifiedCount = 0;
        muse::async::Asyncable stackProbe;
        if (auto n = globalContext() ? globalContext()->currentNotation() : nullptr; n && n->undoStack()) {
            n->undoStack()->stackChanged().onNotify(&stackProbe, [&stackNotifiedCount]() { ++stackNotifiedCount; });
        }
        setServerMode(QStringLiteral("zero_xml"));
        m_sidecarError.clear();
        runStripSingleOmrUncertainOnCurrent(0, true);
        waitNotBusy();
        const int actionCountAfterTrunc = curActionCount();
        checks["b12_r6_05_history_count_truncated"] = hadNativeRedoBeforeBranch
            && (actionCountAfterTrunc < actionCountBeforeTrunc)
            && (stackNotifiedCount > 0);
        const bool nativeRedoTruncated = !m_nativeCanRedo && !m_canRedo && (m_scanChecks.size() == 2) && (curNativeIdx() == idxBeforeNative);
        redo();
        pump(150);
        const bool redoDidNotResurrect = (curNativeIdx() == idxBeforeNative) && (m_scanChecks.size() == 2);
        undo();
        pump(150);
        const bool branchUndoRestored = (m_scanChecks.size() == 3) && (curNativeIdx() == idxBeforeNative);
        redo();
        pump(150);
        const bool branchRedoReapplied = (m_scanChecks.size() == 2) && (curNativeIdx() == idxBeforeNative) && !m_nativeCanRedo;
        checks["b12_08_branch_truncates_native_redo"] = hadNativeRedoBeforeBranch && nativeRedoTruncated
            && redoDidNotResurrect && branchUndoRestored && branchRedoReapplied;

        // B12-R4-03: Switching OMR input prunes stale session-only undo snapshot AND immediately refreshes undo state/action name!
        const bool hadSessionUndoBeforeSwitch = m_preferControllerUndo;
        setOmrInputFilePath(outDir + QStringLiteral("/other_scan.pdf"));
        pump(100);
        checks["b12_r4_03_switch_scan_refreshes_undo"] = hadSessionUndoBeforeSwitch && !m_preferControllerUndo
            && !m_undoActionName.contains(QStringLiteral("确认单个")) && !m_undoActionName.contains(QStringLiteral("Confirm Single"));

        report["checks"] = checks;
        report["last_error"] = m_sidecarError;
        writeAtomic(outDir + QStringLiteral("/single_pin_qa.json"), QJsonDocument(report).toJson(QJsonDocument::Indented));
        stopSharedSidecar();
        QTimer::singleShot(200, qApp, &QCoreApplication::quit);
        QTimer::singleShot(1500, this, []() { std::_Exit(0); });
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_UPDATE")
        && QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
        class LocalUpdates final : public QNetworkAccessManager {
        public:
            LocalUpdates(QObject* parent, int port) : QNetworkAccessManager(parent), m_port(port) {}
        protected:
            QNetworkReply* createRequest(Operation op, const QNetworkRequest& original, QIODevice* body) override {
                QNetworkRequest request(original);
                QUrl local;
                local.setScheme("http");
                local.setHost("127.0.0.1");
                local.setPort(m_port);
                local.setPath(original.url().path());
                request.setUrl(local);
                return QNetworkAccessManager::createRequest(op, request, body);
            }
        private:
            int m_port;
        };
        const int port = qEnvironmentVariableIntValue("GM_QA_UPDATE");
        if (port < 1024 || port > 65535) {
            QTimer::singleShot(0, qApp, &QCoreApplication::quit);
            return;
        }
        for (auto* inst : activeInstances()) {
            inst->m_nam = new LocalUpdates(inst, port);
        }
        auto* window = findMainQQuickWindow();
        QJsonObject checks;
        if (window && m_hasScore) {
            window->setVisibility(QWindow::Windowed);
            pump(250);
            window->setGeometry(-16000, -16000, 1050, 700);
            pump(370);
            if (qEnvironmentVariableIsSet("GM_QA_EXT_MOCK")) {
                const auto waitState = [&](const QString& expected) {
                    for (int i = 0; i < 100 && m_extensionProgress.value("state").toString() != expected; ++i) pump(40);
                    return m_extensionProgress.value("state").toString() == expected;
                };
                const auto button = QStringLiteral("install_orchestral_soundfont");
                checks["open"] = click("openExtensions") && m_showExtensionsModal;
                checks["manifest"] = click(button) && waitState("resolving") && m_downloadingExtension;
                auto* close = itemByName("extensionsClose");
                checks["locked"] = close && !close->property("enabled").toBool();
                checks["cancel_manifest"] = click("extCancel") && waitState("cancelled") && !m_downloadingExtension;
                checks["size"] = click(button) && waitState("error") && !m_downloadingExtension
                    && m_extensionProgress.value("error").toString().contains("大小");
                report["size_error"] = m_extensionProgress.value("error").toString();
                checks["verify"] = click(button) && waitState("verifying") && m_downloadingExtension;
                QElapsedTimer cancel;
                cancel.start();
                checks["cancel_verify"] = click("extCancel") && waitState("cancelled") && !m_downloadingExtension;
                report["cancel_ms"] = cancel.elapsed();
                checks["instant"] = cancel.elapsed() < 1000;
                checks["checksum"] = click(button) && waitState("error") && !m_downloadingExtension
                    && m_extensionProgress.value("error").toString().contains("SHA-256");
                checks["not_installed"] = itemByName(button) && !QFileInfo::exists(userDataRoot() + "/soundfonts/FluidR3Mono_GM.sf3");
                checks["close"] = click("extensionsClose") && !m_showExtensionsModal;
                report["checks"] = checks;
                writeAtomic(outDir + "/extension.json", QJsonDocument(report).toJson());
                QTimer::singleShot(300, qApp, &QCoreApplication::quit);
                return;
            }
            if (qEnvironmentVariableIsSet("GM_QA_UPDATE_PARALLEL")) {
                auto waitFor = [&](const QString& target) {
                    for (int i = 0; i < 200 && m_downloadProgress.value("state").toString() != target; ++i) pump(50);
                    return m_downloadProgress.value("state").toString() == target;
                };
                auto completedOnDisk = [&](const QString& metaFilePath) -> int {
                    QFile mf(metaFilePath);
                    if (!mf.open(QIODevice::ReadOnly)) return 0;
                    return QJsonDocument::fromJson(mf.readAll()).object().value("completed").toArray().size();
                };
                checks["open"] = click("openAbout") && m_showAboutModal;
                for (int i = 0; i < 100 && m_checkingUpdate; ++i) pump(40);
                checks["available"] = m_updateInfo.value("updateAvailable").toBool()
                    && itemByName("downloadUpdate") && itemByName("openBrowserDownload");
                const QString assetName = QFileInfo(m_updateInfo.value("assetName").toString()).fileName();
                const QString partFile = userDataRoot() + "/updates/" + assetName + ".part";
                const QString metaFile = userDataRoot() + "/updates/" + assetName + ".part.json";
                // Leg 1: start parallel Range download, wait until >=1 chunk commits to .part.json, then cancel
                checks["start_parallel"] = click("downloadUpdate") && waitFor("downloading");
                for (int i = 0; i < 100 && completedOnDisk(metaFile) < 1; ++i) pump(30);
                const int committedBeforeCancel = completedOnDisk(metaFile);
                checks["some_chunks_done"] = committedBeforeCancel >= 1;
                checks["cancel_mid"] = click("cancelUpdate") && waitFor("cancelled") && !m_downloadingUpdate;
                checks["part_kept"] = QFileInfo::exists(partFile) && QFileInfo::exists(metaFile) && !QFileInfo::exists(userDataRoot() + "/updates/" + assetName);
                // Leg 2: resume from .part + .part.json and verify SHA-256 -> deferred
                checks["resumed_complete"] = click("downloadUpdate") && waitFor("deferred");
                checks["part_cleaned"] = !QFileInfo::exists(partFile) && !QFileInfo::exists(metaFile);
                report["committed_before_cancel"] = committedBeforeCancel;
                report["path"] = m_downloadProgress.value("path").toString();
                report["checks"] = checks;
                writeAtomic(outDir + "/update_parallel.json", QJsonDocument(report).toJson());
                QTimer::singleShot(250, qApp, &QCoreApplication::quit);
                return;
            }
            auto waitFor = [&](const QString& target) {
                for (int i = 0; i < 100 && m_downloadProgress.value("state").toString() != target; ++i) pump(40);
                return m_downloadProgress.value("state").toString() == target;
            };
            auto text = [&]() {
                auto* status = itemByName("updateStatus");
                return status ? status->property("text").toString() : QString();
            };
            checks["dirty"] = click("preset_M2") && m_scoreModified;
            checks["open"] = click("openAbout") && m_showAboutModal;
            for (int i = 0; i < 100 && m_checkingUpdate; ++i) pump(40);
            checks["available"] = m_updateInfo.value("updateAvailable").toBool() && itemByName("downloadUpdate");
            checks["save_first"] = click("downloadUpdate") && waitFor("error") && text().contains("保存") && !m_downloadingUpdate;
            checks["undo"] = click("aboutClose") && click("uMa") && !m_scoreModified;
            checks["return"] = click("openAbout") && click("downloadUpdate") && waitFor("downloading");
            const QString defaultCh = appVersion().contains(QLatin1Char('-'))
                ? QStringLiteral("beta")
                : QStringLiteral("stable");
            const QString otherBtnName = (defaultCh == QStringLiteral("beta"))
                ? QStringLiteral("channel_stable")
                : QStringLiteral("channel_beta");
            auto* otherChBtn = itemByName(otherBtnName);
            report["channelDisabled"] = otherChBtn && !otherChBtn->property("enabled").toBool();
            report["parentEnabled"] = otherChBtn && otherChBtn->isEnabled();
            report["hidden"] = !itemByName("downloadUpdate");
            grabPng("busy.png");
            report["clickWhileBusy"] = clickItem(otherChBtn);
            checks["busy"] = otherChBtn && report["channelDisabled"].toBool() && report["hidden"].toBool()
                             && m_downloadingUpdate && !m_checkingUpdate && m_updateInfo.value("channel").toString() == defaultCh;
            checks["cancel"] = click("cancelUpdate") && waitFor("cancelled") && !m_downloadingUpdate;
            checks["verify"] = click("downloadUpdate") && waitFor("verifying") && text().contains("SHA-256");
            checks["cancel_verify"] = click("cancelUpdate") && waitFor("cancelled") && !m_downloadingUpdate;
            checks["size"] = click("downloadUpdate") && waitFor("error") && text().contains("大小");
            checks["defer"] = click("downloadUpdate") && waitFor("deferred") && text().contains("未能启动");
            const auto destination = m_downloadProgress.value("path").toString();
            QFile file(destination);
            checks["verified_file"] = file.open(QIODevice::ReadOnly) && file.readAll() == QByteArray("QA text fixture only");
            grabPng("update.png");
            pump(1400);
            checks["window"] = window->isVisible() && m_hasScore && !m_scoreModified && click("aboutClose") && !m_showAboutModal;
        }
        report["checks"] = checks;
        report["progress"] = QJsonObject::fromVariantMap(m_downloadProgress);
        writeAtomic(outDir + "/update.json", QJsonDocument(report).toJson());
        QTimer::singleShot(250, qApp, &QCoreApplication::quit);
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_SUPPORT")
        && QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
        QJsonObject checks;
        auto* window = findMainQQuickWindow();
        if (window) {
            window->setVisibility(QWindow::Windowed);
            pump(230);
            window->setGeometry(-14000, -14000, 1050, 700);
            pump(400);
        }
        auto waitChannel = [&](const QString& channel) {
            for (int i = 0; i < 370 && m_checkingUpdate; ++i) pump(100);
            pump(200);
            report["reply_" + channel] = QJsonObject::fromVariantMap(m_updateInfo);
            return !m_checkingUpdate && m_updateInfo.value("channel").toString() == channel
                && (!m_updateInfo.value("latestVersion").toString().isEmpty()
                    || !m_updateInfo.value("error").toString().isEmpty()
                    || m_updateInfo.value("noReleaseInChannel").toBool());
        };
        checks["extensions"] = click("openExtensions") && m_showExtensionsModal;
        const QString path = userDataRoot() + "/soundfonts/FluidR3Mono_GM.sf3";
        const QByteArray fixture("QA placeholder. Never installed.");
        const bool absent = !itemByName("uninstall_orchestral_soundfont") && !QFileInfo::exists(path);
        checks["refresh"] = absent && writeAtomic(path, fixture) && click("refreshExtensions")
            && itemByName("uninstall_orchestral_soundfont");
        if (checks["refresh"].toBool()) {
            const bool clicked = click("uninstall_orchestral_soundfont");
            pump(240);
            auto* destination = itemByName("removeTarget");
            checks["confirm_target"] = clicked && destination && QFileInfo(destination->property("text").toString()) == QFileInfo(path);
            grabPng("extension_confirmation.png");
            checks["cancel_remove"] = click("cancelRemove");
            pump(230);
            QFile untouched(path);
            checks["retained"] = untouched.open(QIODevice::ReadOnly) && untouched.readAll() == fixture
                && itemByName("uninstall_orchestral_soundfont") && !itemByName("cancelRemove");
        }
        checks["extensions_close"] = click("extensionsClose") && !m_showExtensionsModal;
        checks["extensions_x"] = click("openExtensions") && m_showExtensionsModal
            && click("extensionsX") && !m_showExtensionsModal;
        checks["about"] = click("openAbout") && m_showAboutModal;
        const bool isPre = appVersion().contains(QLatin1Char('-'));
        if (isPre) {
            checks["beta"] = waitChannel("beta");
            checks["stable"] = click("channel_stable") && waitChannel("stable");
            checks["switch_back"] = click("channel_beta") && waitChannel("beta");
        } else {
            checks["stable"] = waitChannel("stable");
            checks["beta"] = click("channel_beta") && waitChannel("beta");
            checks["switch_back"] = click("channel_stable") && waitChannel("stable");
        }
        checks["check"] = click("checkUpdate") && waitChannel(isPre ? QStringLiteral("beta") : QStringLiteral("stable"));
        checks["diagnostics"] = click("exportSummary") && !m_lastDiagnosticsNotice.isEmpty();
        checks["snapshot"] = grabPng("about.png");
        auto* summary = itemByName("workspaceMessage");
        checks["summary_wrap"] = summary && window && summary->property("text").toString().contains(".zip")
            && summary->property("contentWidth").toDouble() > 0
            && summary->property("contentWidth").toDouble() <= summary->width() + 1
            && summary->mapToScene(QPointF(summary->width(), 0)).x() <= window->width() + 1;
        checks["about_close"] = click("aboutClose") && !m_showAboutModal;
        checks["about_x"] = click("openAbout") && m_showAboutModal && click("aboutX") && !m_showAboutModal;
        report["support"] = checks;
        writeAtomic(outDir + "/support.json", QJsonDocument(report).toJson());
        QTimer::singleShot(300, qApp, &QCoreApplication::quit);
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_PARTS")
        && QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
        const bool jianpu = qEnvironmentVariableIsSet("GM_QA_JP");
        if (QCoreApplication::arguments().size() > 1 && (!jianpu ||
                QFileInfo(QCoreApplication::arguments().last()).fileName().startsWith("from_jianpu_"))) {
            const QString base = QFileInfo(QCoreApplication::arguments().last()).fileName().startsWith("merged_")
                ? "merged" : "preview";
            report["opened"] = QCoreApplication::arguments().last();
            report["parts"] = m_partsList.size();
            report["saved"] = projectFilesController() && projectFilesController()->saveProject(
                muse::io::path_t(outDir + "/" + base + ".mscz"));
            writeAtomic(outDir + "/" + base + ".json", QJsonDocument(report).toJson());
            QTimer::singleShot(250, qApp, &QCoreApplication::quit);
            return;
        }
        QCoreApplication::setAttribute(Qt::AA_DontUseNativeDialogs);
        auto choose = [&](const QString& button, const QStringList& paths) {
            bool handled = false;
            QTimer driver;
            driver.setInterval(100);
            QPointer<QFileDialog> pending;
            int attempts = 0;
            connect(&driver, &QTimer::timeout, this, [&]() {
                auto* dialog = qobject_cast<QFileDialog*>(QApplication::activeModalWidget());
                if (!dialog) return;
                if (!pending) {
                    pending = dialog;
                    if (paths.isEmpty()) {
                        handled = true;
                        dialog->reject();
                        return;
                    }
                    dialog->setDirectory(QFileInfo(paths.first()).absolutePath());
                    return;
                }
                if (++attempts > 12) { dialog->reject(); return; }
                if (attempts == 3) {
                    if (auto* input = dialog->findChild<QLineEdit*>("fileNameEdit")) {
                        QStringList entries;
                        for (const auto& path : paths) entries << QStringLiteral("\"%1\"").arg(QFileInfo(path).fileName());
                        input->setFocus();
                        input->selectAll();
                        input->insert(paths.size() == 1 ? QFileInfo(paths.first()).fileName() : entries.join(" "));
                    }
                }
                if (attempts == 5) {
                    handled = dialog->selectedFiles().size() == paths.size();
                    report[button + "_selected"] = QJsonArray::fromStringList(dialog->selectedFiles());
                    static_cast<QDialog*>(dialog)->accept();
                }
            });
            driver.start();
            const bool clicked = click(button);
            driver.stop();
            return clicked && handled && attempts <= 12;
        };
        auto waitIdle = [&]() {
            for (int i = 0; i < 600 && m_sidecarBusy; ++i) pump(100);
            pump(250);
            return !m_sidecarBusy && m_sidecarError.isEmpty();
        };
        auto waitChild = [&](const QString& name) {
            for (int i = 0; i < 280 && !QFileInfo::exists(outDir + "/" + name + ".json"); ++i) pump(100);
            return QFileInfo(outDir + "/" + name + ".json").size() > 0;
        };
        QJsonObject checks;
        if (qEnvironmentVariableIsSet("GM_QA_SCAN_BOOK")) {
            const auto book = outDir + "/三页 #1.tiff";
            checks["panel"] = click("rail1") && m_activeMode == 1;
            checks["pick"] = choose("pickOmr", {book}) && QFileInfo(m_omrInputFilePath) == QFileInfo(book);
            checks["start"] = click("compareScan");
            for (int i = 0; i < 380 && m_omrComparePages.size() < 3 && m_sidecarError.isEmpty(); ++i) pump(100);
            report["error"] = m_sidecarError;
            report["pages"] = QJsonArray::fromVariantList(m_omrComparePages);
            auto at = [&](int index) {
                return m_omrComparePages.size() == 3 && m_showOmrCompare && !m_sidecarBusy
                       && m_omrComparePageIndex == index && m_omrPreviewImagePath == m_omrComparePages[index].toString();
            };
            checks["first"] = at(0);
            checks["second"] = click("nextScan") && at(1);
            checks["third"] = click("nextScan") && at(2);
            if (auto* next = itemByName("nextScan")) {
                const auto enabled = next->property("enabled");
                report["endProperty"] = enabled.toBool();
                report["endItem"] = next->isEnabled();
                report["endOpacity"] = next->parentItem()->opacity();
                const auto pos = next->mapToScene(next->boundingRect().center());
                auto* w = next->window();
                for (auto type : { QEvent::MouseButtonPress, QEvent::MouseButtonRelease }) {
                    QMouseEvent e(type, pos, w->mapToGlobal(pos.toPoint()), Qt::LeftButton,
                                  type == QEvent::MouseButtonPress ? Qt::LeftButton : Qt::NoButton, Qt::NoModifier);
                    QCoreApplication::sendEvent(w, &e);
                }
                pump(150);
                checks["end"] = enabled.isValid() && !enabled.toBool() && next->parentItem()->opacity() < 0.5 && at(2);
            }
            checks["previous"] = click("prevScan") && at(1);
            checks["hide"] = click("hideScMa") && !m_showOmrCompare;
            checks["restore"] = click("compareScan") && at(1);
            auto* scanRoot = itemByName("qaStudioRoot");
            const auto initialZoom = scanRoot ? scanRoot->property("scanZoom").toDouble() : 0.0;
            checks["zoom"] = scanRoot && initialZoom > 0 && click("zmInMa") && scanRoot->property("scanZoom").toDouble() > initialZoom;
            checks["shot"] = grabPng("tiff.png");
            checks["switch"] = choose("pickOmr", {outDir + "/broken.png"}) && m_omrComparePages.isEmpty() && !m_showOmrCompare;
            checks["invalid"] = click("compareScan") && !m_showOmrCompare && !m_sidecarError.isEmpty()
                && m_omrPreviewImagePath.isEmpty() && m_omrComparePages.isEmpty();
            report["invalidMessage"] = m_sidecarError;
            report["checks"] = checks;
            writeAtomic(outDir + "/scanbook.json", QJsonDocument(report).toJson());
            QTimer::singleShot(300, qApp, &QCoreApplication::quit);
            return;
        }
        if (jianpu) {
            auto* root = itemByName("qaStudioRoot");
            checks["orchestra"] = root && m_partsList.size() == 5 && m_measureCount == 99;
            checks["quick_cancel"] = choose("quickPdf", {}) && !QFileInfo::exists(outDir + "/score.pdf");
            checks["quick_pdf"] = choose("quickPdf", { outDir + "/score.pdf" })
                && QFileInfo(outDir + "/score.pdf").size() > 5000;
            checks["quick_wrong_suffix"] = choose("quickPdf", { outDir + "/not-a-pdf.musicxml" })
                && !QFileInfo::exists(outDir + "/not-a-pdf.musicxml");
            checks["quick_uppercase"] = choose("quickPdf", { outDir + "/concert.PDF" })
                && QFileInfo(outDir + "/concert.PDF").size() > 5000;
            checks["panel"] = click("rail3") && m_activeMode == 3;
            checks["select_part"] = click("jpPart_1") && root && root->property("selectedJianpuPartIndex").toInt() == 1;
            auto converted = [&](const QString& button) {
                if (!click(button) || !waitIdle()) return false;
                for (int i = 0; i < 160 && (!itemByName("jpPdfMa") || !itemByName("showJp")); ++i) pump(100);
                return itemByName("jpPdfMa") && itemByName("showJp") && !m_jianpuText.isEmpty();
            };
            checks["convert"] = converted("convertJianpu");
            report["part_message"] = m_sidecarMessage;
            report["draft"] = m_jianpuText.left(100);
            report["original_pdf"] = m_lastJianpuPdfPath;
            checks["enlarge"] = click("showJp") && root && root->property("showJianpuLightbox").toBool();
            checks["close"] = click("closeJp") && root && !root->property("showJianpuLightbox").toBool();
            checks["cancel_pdf"] = choose("jpPdfMa", {}) && !QFileInfo::exists(outDir + "/jianpu.pdf");
            checks["export"] = choose("jpPdfMa", { outDir + "/jianpu.pdf" })
                && QFileInfo(outDir + "/jianpu.pdf").size() > 1000;
            checks["jp_wrong_suffix"] = choose("jpPdfMa", { outDir + "/wrong.mscz" })
                && !QFileInfo::exists(outDir + "/wrong.mscz");
            const auto originalPath = m_lastJianpuPdfPath;
            const auto broken = outDir + "/incomplete.pdf";
            const bool staged = writeAtomic(broken, "%PDF-1.4\\nunfinished");
            for (auto* instance : activeInstances()) instance->m_lastJianpuPdfPath = broken;
            checks["jp_truncated"] = staged && choose("jpPdfMa", { outDir + "/bad_export.pdf" })
                && !QFileInfo::exists(outDir + "/bad_export.pdf");
            for (auto* instance : activeInstances()) instance->m_lastJianpuPdfPath = originalPath;
            checks["switch"] = click("jpPart_2") && root && root->property("selectedJianpuPartIndex").toInt() == 2
                && !itemByName("showJp") && !itemByName("jpPdfMa") && !root->property("canLoadJianpu").toBool();
            checks["restore"] = click("jpPart_1") && itemByName("showJp") && itemByName("jpPdfMa");
            checks["fixed"] = converted("jpFixMa");
            const QString music = "1=C 4/4\n| 1 2 3 4 | 5 6 7 1' |";
            auto* editor = itemByName("jpEdit");
            const bool clicked = editor && click("jpEdit");
            if (editor) {
                for (int i = 0; i < 8 && !editor->hasActiveFocus(); ++i) pump(50);
                report["draft_focus"] = editor->hasActiveFocus();
                report["draft_click"] = clicked;
            }
            if (clicked && editor->hasActiveFocus()) {
                QKeyEvent all(QEvent::KeyPress, Qt::Key_A, Qt::ControlModifier);
                QCoreApplication::sendEvent(findMainQQuickWindow(), &all);
                QInputMethodEvent insert;
                insert.setCommitString(music);
                QCoreApplication::sendEvent(editor, &insert);
                pump(200);
                report["entered"] = editor->property("text").toString().left(120);
                checks["typed"] = editor->property("text").toString() == music;
            }
            checks["no_old_preview"] = checks["typed"].toBool() && !itemByName("showJp") && !itemByName("jpPdfMa");
            checks["reverse"] = checks["typed"].toBool() && click("jpToMa") && waitIdle() && waitChild("preview");
            const auto draft = [&]() { return editor ? editor->property("text").toString() : QString(); };
            const bool request = checks["reverse"].toBool() && draft() == music && click("convertJianpu");
            pump(300);
            checks["prompt"] = request && !m_sidecarBusy && itemByName("keepJianpu") && itemByName("replaceJianpu")
                && draft() == music;
            if (!checks["prompt"].toBool()) waitIdle();
            checks["keep"] = checks["prompt"].toBool() && click("keepJianpu") && !m_sidecarBusy
                && !itemByName("replaceJianpu") && draft() == music;
            report["draft_kept"] = draft() == music;
            report["request_clicked"] = request;
            checks["ask_again"] = checks["keep"].toBool() && click("jpFixMa") && itemByName("replaceJianpu");
            checks["replace"] = checks["ask_again"].toBool() && click("replaceJianpu") && waitIdle()
                && !draft().isEmpty() && draft() != music && draft() == m_jianpuText;
            if (checks["replace"].toBool()) {
                for (int i=0; i<80 && m_lastJianpuPdfPath.isEmpty(); ++i) pump(100);
                checks["replace"] = !m_lastJianpuPdfPath.isEmpty() && itemByName("jpPdfMa");
            }
            report["error"] = m_sidecarError;
            report["jianpu"] = checks;
            writeAtomic(outDir + "/jianpu.json", QJsonDocument(report).toJson());
            QTimer::singleShot(300, qApp, &QCoreApplication::quit);
            return;
        }
        checks["split_mode"] = click("rail2") && m_activeMode == 2;
        report["before_edit"] = QFile::copy(exportCurrentScoreTempXml(), outDir + "/before_edit.musicxml");
        checks["split_demo"] = click("splitCurrent") && waitIdle() && m_splitPartItems.size() == 1;
        checks["edit"] = applyIntervalTranspose("M2", "11", -1, false) && m_canUndo;
        report["after_edit"] = QFile::copy(exportCurrentScoreTempXml(), outDir + "/after_edit.musicxml");
        checks["no_stale"] = m_splitPartItems.isEmpty() && !itemByName("batPdfMa");
        if (m_canUndo) undo();
        runSplitCurrentScore(false, true, true);
        checks["edited_while_busy"] = m_sidecarBusy && applyIntervalTranspose("M2", "11", -1, false);
        report["during_edit"] = QFile::copy(exportCurrentScoreTempXml(), outDir + "/during_edit.musicxml");
        waitIdle();
        checks["no_late"] = !m_sidecarBusy && m_splitPartItems.isEmpty() && !m_sidecarError.isEmpty();
        if (m_canUndo) undo();
        for (const auto& name : QStringList{"ptChk", "dvChk", "mrChk"}) {
            auto* box = itemByName(name);
            const bool previous = box && box->property("checked").toBool();
            const bool ready = box && click("splitCurrent") && waitIdle() && !m_splitPartItems.isEmpty()
                               && itemByName("batPdfMa") && itemByName("batMsczMa");
            const QString saved = ready ? m_splitPartItems.first().toMap().value("localPath").toString() : QString();
            const bool switched = ready && QFileInfo(saved).size() > 0 && click(name)
                                  && box->property("checked").toBool() != previous;
            report[name + "_switched"] = switched;
            checks["reset_" + name] = switched && m_splitPartItems.isEmpty() && m_splitPartsDir.isEmpty()
                && !itemByName("batPdfMa") && !itemByName("batMsczMa") && !itemByName("openDirMa")
                && !m_sidecarMessage.isEmpty() && QFileInfo(saved).size() > 0;
            if (switched) click(name);
        }
        checks["cancel_external"] = choose("spFma", {}) && !m_sidecarBusy;
        checks["split_external"] = choose("spFma", { outDir + "/orchestra.musicxml" }) && waitIdle()
            && m_splitPartItems.size() == 5;
        report["split_error"] = m_sidecarError;
        report["split_folder"] = m_splitPartsDir;
        grabPng("parts.png");
        if (m_splitPartItems.size() == 5) {
            const QString batch = outDir + "/batch";
            QDir().mkpath(batch);
            checks["cancel_batch"] = choose("batPdfMa", {}) && !m_sidecarBusy && QDir(batch).isEmpty();
            checks["batch_pdf"] = choose("batPdfMa", { batch }) && waitIdle()
                && QDir(batch).entryList({"*.pdf"}, QDir::Files).size() == 5;
            report["pdf_error"] = m_sidecarError;
            auto batchHashes = [&]() {
                QStringList digests;
                for (const auto& name : QDir(batch).entryList({"*.pdf"}, QDir::Files)) {
                    QFile file(batch + "/" + name);
                    if (file.open(QIODevice::ReadOnly))
                        digests << QString::fromLatin1(QCryptographicHash::hash(file.readAll(), QCryptographicHash::Sha256).toHex());
                }
                return digests;
            };
            const auto originals = batchHashes();
            checks["collision"] = originals.size() == 5 && choose("batPdfMa", { batch }) && !m_sidecarBusy
                && !m_sidecarError.isEmpty() && batchHashes() == originals;
            report["collision_error"] = m_sidecarError;
            checks["batch_mscz"] = choose("batMsczMa", { batch }) && waitIdle()
                && QDir(batch).entryList({"*.mscz"}, QDir::Files).size() == 5;
            report["mscz_error"] = m_sidecarError;
            QStringList files;
            for (const auto& value : m_splitPartItems)
                files << QDir::fromNativeSeparators(value.toMap().value("localPath").toString());
            report["expected_queue"] = QJsonArray::fromStringList(files);
            auto queued = [&]() {
                auto* root = itemByName("qaStudioRoot");
                if (!root) return QStringList();
                const auto value = root->property("mergeFiles");
                return value.canConvert<QJSValue>() ? value.value<QJSValue>().toVariant().toStringList() : value.toStringList();
            };
            checks["external_edit"] = applyIntervalTranspose("M2", "11", -1, false)
                && m_canUndo && m_splitPartItems.size() == 5;
            if (m_canUndo) undo();
            checks["preview"] = click("openSplit_0") && waitChild("preview");
            checks["choose"] = choose("pkMgMa", files) && queued() == files;
            report["queue_first"] = QJsonArray::fromStringList(queued());
            checks["remove"] = click("removeMerge_0") && queued() == files.mid(1);
            report["queue_after_remove"] = QJsonArray::fromStringList(queued());
            const bool cleared = click("clearMerge");
            report["queue_after_clear"] = QJsonArray::fromStringList(queued());
            auto* merge = itemByName("goMgMa");
            report["merge_enabled"] = merge && merge->property("enabled").toBool();
            checks["clear"] = cleared && queued().isEmpty() && merge && !merge->property("enabled").toBool();
            checks["rechoose"] = choose("pkMgMa", files) && queued() == files;
            grabPng("queue.png");
            if (queued().size() == 5) {
                checks["merge"] = click("goMgMa") && waitIdle() && waitChild("merged");
                report["merge_error"] = m_sidecarError;
                report["merge_path"] = m_lastMergeOutputPath;
            }
        }
        report["parts_test"] = checks;
        writeAtomic(outDir + "/parts.json", QJsonDocument(report).toJson());
        QTimer::singleShot(300, qApp, &QCoreApplication::quit);
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_TITLE")
        && QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
        auto* window = findMainQQuickWindow();
        QJsonObject steps;
        QJsonArray layouts;
        if (window && m_hasScore) {
            window->setVisibility(QWindow::Windowed);
            pump(200);
            auto resize = [&](int width) {
                window->setGeometry(-16000, -16000, width, 700);
                pump(250);
            };
            resize(1050);
            steps["history"] = click("history") && m_showHistoryTab && itemByName("Undo/redo history");
            steps["leave"] = click("rail2") && m_activeMode == 2 && !itemByName("Undo/redo history");
            steps["return"] = click("history") && m_activeMode == 0 && m_showHistoryTab && itemByName("Undo/redo history");
            steps["tools"] = click("editToolsTab") && !m_showHistoryTab && itemByName("apClefMa");
            steps["extensions"] = click("compactMenu") && click("menuExtensions") && m_showExtensionsModal
                && click("extensionsClose") && !m_showExtensionsModal;
            steps["about"] = click("compactMenu") && click("menuAbout") && m_showAboutModal
                && click("aboutX") && !m_showAboutModal;
            for (const bool compare : {false, true}) {
                if (compare) {
                    QImage page(240, 400, QImage::Format_RGB32);
                    page.fill(Qt::white);
                    const auto path = outDir + "/title_scan.png";
                    if (page.save(path)) loadOmrCompareDemo(path);
                    setShowOmrCompare(false);
                    for (auto* instance : activeInstances()) {
                        instance->m_scoreTitle = "Rimsky-Korsakov · Symphonic Suite · 交响组曲连排修订总谱";
                        emit instance->scoreStateChanged();
                    }
                }
                for (const bool zh : {true, false}) {
                if (isZhLang() != zh) toggleLanguage();
                for (int width : {1050, 1150, 1160, 1280, 1320, 1380, 1440, 1550, 1770, 1920}) {
                    resize(width);
                    auto* grip = itemByName("windowGrip");
                    auto* close = itemByName("closeWindowButton");
                    QJsonObject bounds;
                    bounds["zh"] = isZhLang();
                    bounds["expected"] = width;
                    bounds["width"] = window->width();
                    bounds["grip"] = grip ? grip->width() : -1;
                    bounds["scan"] = !m_omrComparePages.isEmpty();
                    bounds["expanded"] = itemByName("expandedCommands") != nullptr;
                    bounds["compare_button"] = itemByName("toggleComparison") != nullptr;
                    bounds["compact"] = itemByName("compactMenu") != nullptr;
                    bounds["edge"] = close ? close->mapToScene(QPointF(close->width(),0)).x() : -1;
                    layouts.append(bounds);
                }
                }
            }
            steps["language"] = itemByName("languagePicker") != nullptr && (toggleLanguage(), isZhLang());
            resize(1280);
            steps["maximize"] = click("maximizeWindowButton");
            pump(350);
            steps["maximize"] = steps["maximize"].toBool() && window->visibility() == QWindow::Maximized;
            steps["restore"] = click("maximizeWindowButton");
            pump(350);
            steps["restore"] = steps["restore"].toBool() && window->visibility() == QWindow::Windowed;
            steps["minimize"] = click("minimizeWindowButton");
            pump(350);
            steps["minimize"] = steps["minimize"].toBool() && window->visibility() == QWindow::Minimized;
            window->setVisibility(QWindow::Windowed);
            pump(350);
            steps["intact"] = window->isVisible() && !m_scoreModified && m_measureCount == 49;
        }
        report["steps"] = steps;
        report["layouts"] = layouts;
        writeAtomic(outDir + "/title.json", QJsonDocument(report).toJson());
        QTimer::singleShot(300, qApp, &QCoreApplication::quit);
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_TRANSPORT")) {
        auto* window = findMainQQuickWindow();
        if (!window || !m_hasScore) {
            writeAtomic(outDir + "/transport.json", QJsonDocument(report).toJson());
            QTimer::singleShot(0, qApp, &QCoreApplication::quit);
            return;
        }
        auto key = [&](int code) {
            for (const auto type : { QEvent::KeyPress, QEvent::KeyRelease }) {
                QKeyEvent event(type, code, Qt::NoModifier);
                QCoreApplication::sendEvent(window, &event);
            }
            pump(220);
        };
        const auto state = globalContext()->playbackState();
        auto record = [&](const QString& phase) {
            auto* label = itemByName("playLabel");
            QJsonObject entry;
            entry["label"] = label ? label->property("text").toString() : QString();
            entry["running"] = isPlaying();
            entry["time"] = state ? double(state->playbackPosition()) : -1.0;
            report[phase] = entry;
        };
        record("initial");
        report["clicked"] = click("playButton");
        for (int i=0; i<32 && !isPlaying(); ++i) pump(80);
        record("started");
        pump(360);
        record("advanced");
        key(Qt::Key_Space);
        record("space");
        if (isPlaying()) click("playButton");
        record("paused");
        report["resume"] = click("playButton");
        pump(340);
        record("resumed");
        if (isPlaying()) click("playButton");
        pump(180);
        record("end");
        writeAtomic(outDir + "/transport.json", QJsonDocument(report).toJson());
        auto toggle = [&](const QString& name, const QString& panel) {
            QJsonArray values;
            values.append(itemByName(panel) != nullptr);
            for (int i = 0; i<2; ++i) {
                if (!click(name)) break;
                pump(320);
                values.append(itemByName(panel) != nullptr);
                if (!i) grabPng(name + ".png");
            }
            report[panel] = values;
        };
        toggle("qaPalettes","palettesPanel");
        toggle("qaMixer","mixerPanel");
        key(Qt::Key_N);
        report["noteInput"] = m_isNoteInput;
        key(Qt::Key_Escape);
        report["noteExit"] = !m_isNoteInput;
        window->setVisibility(QWindow::Windowed);
        pump(240);
        window->setGeometry(-14000,-14000,1280,800);
        pump(450);
        auto zoom = [this]() {
            auto notation = globalContext()->currentNotation();
            return notation && notation->viewState() ? notation->viewState()->zoomPercentage().val : -1;
        };
        report["width"] = window->width();
        for (const auto& action : QStringList { "zoomIn", "zoomOut", "zoomReset" }) {
            if (action == "zoomReset" && zoom() == 100) {
                triggerZoomIn();
                pump(180);
            }
            report[action + "Before"] = zoom();
            report[action + "Open"] = click("compactMenu");
            pump(170);
            if (action == "zoomIn") grabPng("compact.png");
            const bool hit = click(action);
            report[action + "Hit"] = hit;
            if (!hit) key(Qt::Key_Escape);
            pump(200);
            report[action + "After"] = zoom();
        }
        QJsonArray inspector;
        inspector.append(itemByName("inspectorPanel") != nullptr);
        for (int n=0; n<2; ++n) {
            if (!click("compactMenu")) break;
            pump(160);
            if (!click("qaInspector")) break;
            pump(320);
            inspector.append(itemByName("inspectorPanel") != nullptr);
        }
        report["inspectorPanel"] = inspector;
        if (QDir(outDir).absoluteFilePath("UserData") == QDir(userDataRoot()).absolutePath()) {
            const QString testFile = outDir + "/recent_check.musicxml";
            if (QFile::copy(exportCurrentScoreTempXml(), testFile)) {
                recordRecentScore(testFile, "QA first");
                recordRecentScore(testFile, "QA first");
                report["recentCount"] = m_recentScores.size();
                report["recentOpen"] = click("recentButton");
                pump(180);
                auto* row = itemByName("recentEntry");
                report["recentLabel"] = row ? row->property("text").toString() : QString();
                report["recentClear"] = click("recentClear");
                pump(180);
                refreshScoreState();
                report["recentRemaining"] = m_recentScores.size();
                if (click("recentButton")) {
                    pump(150);
                    report["recentEmpty"] = itemByName("recentEmpty") && !itemByName("recentEntry");
                    key(Qt::Key_Escape);
                }
                report["recentFilePreserved"] = QFileInfo(testFile).size() > 0;
                // Model another window changing the profile after this controller loaded it.
                const QString history = recentScoresPath();
                const QString other = outDir + "/other.musicxml";
                auto readHistory = [&]() {
                    QFile file(history);
                    return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray();
                };
                const auto external = QJsonDocument(QJsonArray { QJsonObject {
                    { "name", "Other rehearsal" }, { "path", other }
                } }).toJson();
                if (QFile::copy(testFile, other) && writeAtomic(history, external)) {
                    report["recentReload"] = click("recentButton") && itemByName("recentEntry")
                        && itemByName("recentEntry")->property("text").toString() == "Other rehearsal";
                    key(Qt::Key_Escape);
                    recordRecentScore(testFile, "Original");
                    recordRecentScore(testFile, "New title");
                    const auto rows = QJsonDocument::fromJson(readHistory()).array();
                    report["recentMerge"] = rows.size() == 2 && rows.at(1).toObject().value("path").toString() == other;
                    report["recentRename"] = rows.size() > 0 && rows.at(0).toObject().value("name").toString() == "New title";
                    const auto before = readHistory();
                    const auto visible = m_recentScores;
                    QFile competing(history + ".lock");
                    if (tryProfileLock(competing)) {
                        recordRecentScore(other, "Blocked");
                        report["recentLock"] = readHistory() == before && m_recentScores == visible;
                        clearRecentScores();
                        report["recentClearLock"] = readHistory() == before && m_recentScores == visible;
                    }
                    competing.close();
                    if (writeAtomic(history, "[broken")) {
                        recordRecentScore(testFile, "Cancelled");
                        report["recentBroken"] = readHistory() == "[broken";
                    }
                    clearRecentScores();
                }
            }
        }
        writeAtomic(outDir + "/transport.json", QJsonDocument(report).toJson());
        QTimer::singleShot(250, qApp, &QCoreApplication::quit);
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_V090_SUITE")) {
        auto* window = findMainQQuickWindow();
        if (window) {
            window->setVisibility(QWindow::Windowed);
            pump(180);
            window->setGeometry(-24000, -24000, 1440, 880);
            pump(350);
        }
        auto waitIdle = [&](int maxSteps = 250) {
            for (int i = 0; i < maxSteps && m_sidecarBusy; ++i) pump(100);
            pump(250);
        };
        auto waitPhaseFile = [&](const QString& fname, int maxSteps = 350) -> QJsonObject {
            const QString fp = outDir + QStringLiteral("/") + fname;
            for (int i = 0; i < maxSteps && !QFileInfo::exists(fp); ++i) pump(100);
            QFile f(fp);
            if (!f.open(QIODevice::ReadOnly)) return {};
            return QJsonDocument::fromJson(f.readAll()).object();
        };

        const QString phase = qEnvironmentVariable("GM_QA_V090_PHASE").trimmed();
        if (phase == QStringLiteral("omr_bbox_child")) {
            pump(500);
            report["omr_heatmap_count"] = m_omrMeasureConfidence.size();
            report["omr_bbox_count"] = m_omrMeasureBboxes.size();
            report["omr_compare_open"] = m_showOmrCompare;
            report["active_highlight_valid"] = m_activeScanHighlight.value(QStringLiteral("valid")).toBool();
            report["active_highlight_measure"] = m_activeScanHighlight.value(QStringLiteral("measure")).toInt();
            auto* bboxItem = itemByName("scanMeasureBbox");
            report["scan_bbox_item_found"] = (bboxItem != nullptr);
            report["scan_bbox_visible"] = (bboxItem != nullptr && bboxItem->isVisible());
            if (itemByName("heatmap_1")) {
                click("heatmap_1");
                pump(300);
                report["after_jump_measure"] = m_currentMeasure;
                report["after_jump_highlight_measure"] = m_activeScanHighlight.value(QStringLiteral("measure")).toInt();
                report["after_jump_highlight_bar_pos"] = m_activeScanHighlight.value(QStringLiteral("bar_position")).toInt();
            }
            report["shot_omr_bbox_light"] = grabPng("qa_v090_omr_bbox_light.png");
            writeAtomic(outDir + QStringLiteral("/qa_v090_omr.json"), QJsonDocument(report).toJson());
            if (globalContext()) globalContext()->setCurrentProject(nullptr);
            QTimer::singleShot(200, qApp, &QCoreApplication::quit);
            return;
        }

        const QString proEndpoint = qEnvironmentVariable("GM_QA_PRO_ENDPOINT").trimmed();
        const QString proKey = qEnvironmentVariable("GM_QA_PRO_KEY").trimmed();
        const QString scanPng = qEnvironmentVariable("GM_QA_SCAN_PNG").trimmed();
        const QString batchFile1 = qEnvironmentVariable("GM_QA_BATCH_1").trimmed();
        const QString batchFile2 = qEnvironmentVariable("GM_QA_BATCH_2").trimmed();

        // Pillar 5: Zero-Config Pro Node UI (endpoint hidden by default!)
        report["mode1_click"] = click("rail1") && m_activeMode == 1;
        pump(350);
        auto* epField = itemByName("providerEndpointField");
        report["pro_endpoint_hidden_by_default"] = (epField == nullptr || !epField->isVisible());
        report["pro_toggle_adv_visible"] = (itemByName("toggleEndpointCfg") != nullptr);
        report["pro_afdian_btn_visible"] = (itemByName("openAfdianStoreBtn") != nullptr);
        report["shot_mode1_zeroconfig"] = grabPng("qa_v090_mode1_zeroconfig.png");

        // Pillar 2: Zero "第 0 小节 / m.0" label verification
        report["initial_measure_label"] = currentMeasureLabel();
        report["pickup_label_zh_en"] = formatBarLabel(0, false);
        report["zero_bar_bug_eliminated"] = !currentMeasureLabel().contains(QStringLiteral("m.0"))
            && !formatBarLabel(0, false).contains(QStringLiteral("0"));

        // Pillar 3: OMR Scan Vermilion BBox Linkage
        if (!proEndpoint.isEmpty() && !scanPng.isEmpty() && QFileInfo::exists(scanPng)) {
            activateOmrLicense(proEndpoint, proKey);
            waitIdle(150);
            setOmrInputFilePath(scanPng);
            pump(150);
            qputenv("GM_QA_V090_PHASE", "omr_bbox_child");
            runOmrScan(scanPng, QStringLiteral("external_provider"), QStringLiteral("1"), false, false);
            report["omr_bbox_phase"] = waitPhaseFile(QStringLiteral("qa_v090_omr.json"), 450);
            qunsetenv("GM_QA_V090_PHASE");
            waitIdle(100);
        }

        // Pillar 1, 4, 6: In-Place Mutation + True 1-Step Undo/Redo + Rust Sub-10ms Inspect + v0.9.0 Librarian Suite
        report["mode2_click"] = click("rail2") && m_activeMode == 2;
        pump(200);
        report["librarian_tab_click"] = click("librarianTab");
        pump(300);
        // Rust sub-10ms rehearsal count should already have run without Python
        report["rehearsal_initial_rust"] = m_rehearsalLayerCount;
        const int origBars = m_measureCount;
        const int origParts = m_partsList.size();
        report["orig_bars"] = origBars;
        report["orig_parts"] = origParts;

        // 1) In-place Bowings Propagation -> verify Rust inspect > 0 -> 1-step Undo -> Redo -> Strip!
        runPropagateBowingsOnCurrent(QStringLiteral("P1"), QStringList{ QStringLiteral("P2") }, QString(), true, true, false, true, true, true);
        waitIdle(200);
        runRehearsalLayerOnCurrent(QStringLiteral("inspect"));
        pump(200);
        report["inplace_bowings_can_undo"] = m_canUndo;
        report["inplace_bowings_undo_label"] = m_undoActionName;
        report["inplace_bowings_rehearsal_cnt"] = m_rehearsalLayerCount;
        report["inplace_bowings_error"] = m_sidecarError;
        undo();
        pump(300);
        runRehearsalLayerOnCurrent(QStringLiteral("inspect"));
        pump(200);
        report["after_undo_rehearsal_cnt"] = m_rehearsalLayerCount;
        report["after_undo_can_redo"] = m_canRedo;
        redo();
        pump(300);
        runRehearsalLayerOnCurrent(QStringLiteral("inspect"));
        pump(200);
        report["after_redo_rehearsal_cnt"] = m_rehearsalLayerCount;
        runRehearsalLayerOnCurrent(QStringLiteral("strip"), QString(), true);
        waitIdle(200);
        runRehearsalLayerOnCurrent(QStringLiteral("inspect"));
        pump(200);
        report["after_strip_rehearsal_cnt"] = m_rehearsalLayerCount;

        // 2) In-place Vi-de Excise -> verify bar count drops -> 1-step Undo restores!
        runVideCutOnCurrent(QStringLiteral("2-3"), QStringLiteral("excise"), QStringLiteral("A"), true, true);
        waitIdle(200);
        report["inplace_vide_bars_after"] = m_measureCount;
        undo();
        pump(300);
        report["inplace_vide_bars_after_undo"] = m_measureCount;

        // 3) In-place Wind Condense (2 -> 1 part) -> Explode (1 -> 2 parts)
        runCondenseWindsOnCurrent(QStringLiteral("P1"), QStringLiteral("P2"), QStringLiteral("Violins 1-2"), true);
        waitIdle(200);
        report["condense_parts_after"] = m_partsList.size();
        report["condense_error"] = m_sidecarError;
        runExplodeWindsOnCurrent(QStringLiteral("P1"), QStringLiteral("Violin I"), QStringLiteral("Violin II"), true);
        waitIdle(200);
        report["explode_parts_after"] = m_partsList.size();
        report["explode_error"] = m_sidecarError;

        // 4) In-place Transposing-Instrument Substitution (P1 -> Clarinet in A)
        runSubstituteInstrumentOnCurrent(QStringLiteral("P1"), QStringLiteral("clarinet_a"), true);
        waitIdle(200);
        report["sub_inst_p1_name"] = m_partsList.isEmpty() ? QString() : m_partsList.first().toMap().value(QStringLiteral("name")).toString();
        report["sub_inst_error"] = m_sidecarError;
        undo();
        pump(300);

        // 5) In-place Concert Paper Layout (B4) + v0.9.1 Smart Page-Turn Optimizer + Booklet PDF
        runConcertLayoutOnCurrent(QStringLiteral("b4"), true, true);
        waitIdle(200);
        report["concert_layout_error"] = m_sidecarError;
        runOptimizePageTurnsOnCurrent(QStringLiteral("b4"), 4, true, true);
        waitIdle(200);
        report["page_turns_error"] = m_sidecarError;
        report["undo_compressed_bytes"] = inPlaceUndoCompressedBytes();
        undo();
        pump(250);
        runExportBookletPdfOnCurrent(QStringLiteral("b4"), true);
        waitIdle(250);
        const QString bkPath = userExportsDir() + QStringLiteral("/selftest_booklet_b4.pdf");
        report["booklet_pdf_exists"] = QFileInfo::exists(bkPath) && QFileInfo(bkPath).size() > 1000;
        report["booklet_error"] = m_sidecarError;

        // 6) v0.9.2 Berlin-Philharmonic Pillars Live GUI E2E: Consistency Audit -> Sync -> Renumber -> Divisi Split/Condense -> Auto Clef -> Stage Desk Kit ZIP
        runAuditScoreConsistencyOnCurrent();
        waitIdle(250);
        report["v092_audit_status"] = m_consistencyAudit.value(QStringLiteral("status")).toString();
        report["v092_audit_parts"] = m_consistencyAudit.value(QStringLiteral("parts_audited")).toInt();
        report["v092_audit_error"] = m_sidecarError;

        runSyncStructuralMarksOnCurrent(true);
        waitIdle(250);
        report["v092_sync_error"] = m_sidecarError;
        report["v092_sync_audit_after"] = m_consistencyAudit.value(QStringLiteral("status")).toString();

        runRenumberRehearsalsOnCurrent(QStringLiteral("letters_skip_i"), QStringLiteral("A"), 2, true);
        waitIdle(250);
        report["v092_renumber_error"] = m_sidecarError;
        undo();
        pump(250);

        runSplitStringDivisiOnCurrent(QStringLiteral("P1"), 0, 0, true);
        waitIdle(250);
        report["v092_divisi_split_parts"] = m_partsList.size();
        report["v092_divisi_split_error"] = m_sidecarError;
        undo();
        pump(250);

        runConvertPartClefOnCurrent(QStringLiteral("P1"), QStringLiteral("alto"), 1, 2, true);
        waitIdle(250);
        report["v092_clef_error"] = m_sidecarError;
        undo();
        pump(250);

        runExportStageDeskKitOnCurrent(QStringLiteral("classical_12_10_8_8_6"), QStringLiteral("b4"));
        waitIdle(350);
        const QString dkPath = userExportsDir() + QStringLiteral("/selftest_desk_kit_classical_12_10_8_8_6.zip");
        report["v092_desk_kit_zip_exists"] = QFileInfo::exists(dkPath) && QFileInfo(dkPath).size() > 500;
        report["v092_desk_kit_error"] = m_sidecarError;

        // 6b) v0.9.3 Berlin-Philharmonic Score Order + Conductor Piano Reduction + Instrumentation Sheet Live E2E
        runStandardizeOrderOnCurrent(QStringLiteral("philharmonic_full"), true, true);
        waitIdle(250);
        report["v093_std_order_error"] = m_sidecarError;
        undo();
        pump(250);

        runPianoReductionOnCurrent(true, true, true);
        waitIdle(250);
        report["v093_reduction_parts_after"] = m_partsList.size();
        report["v093_reduction_error"] = m_sidecarError;
        undo();
        pump(250);

        runAnalyzeInstrumentationOnCurrent(QStringLiteral("classical_12_10_8_8_6"));
        waitIdle(250);
        report["v093_inst_shorthand"] = m_instrumentationReport.value(QStringLiteral("daniels_shorthand")).toString();
        report["v093_inst_error"] = m_sidecarError;

        runExportInstrumentationPdfOnCurrent(QStringLiteral("classical_12_10_8_8_6"));
        waitIdle(250);
        const QString instPdfPath = userExportsDir() + QStringLiteral("/selftest_instrumentation_classical_12_10_8_8_6.pdf");
        report["v093_inst_pdf_exists"] = QFileInfo::exists(instPdfPath) && QFileInfo(instPdfPath).size() > 500;
        report["v093_inst_pdf_error"] = m_sidecarError;

        // 6c) v0.9.4 Pre-Concert Stage-Readiness Audit, Certificate PDF, Auto-Prepare & Concert/Transposed Toggle
        runPreconcertReadinessOnCurrent(QStringLiteral("classical_12_10_8_8_6"), QStringLiteral("philharmonic_full"), QStringLiteral("b4"));
        waitIdle(250);
        report["v094_readiness_score"] = m_readinessReport.value(QStringLiteral("score"), -1).toInt();
        report["v094_readiness_grade"] = m_readinessReport.value(QStringLiteral("grade")).toString();
        report["v094_readiness_error"] = m_sidecarError;

        runExportReadinessPdfOnCurrent(QStringLiteral("classical_12_10_8_8_6"), QStringLiteral("philharmonic_full"), QStringLiteral("b4"));
        waitIdle(250);
        const QString rdyPdfPath = userExportsDir() + QStringLiteral("/selftest_readiness_b4.pdf");
        report["v094_readiness_pdf_exists"] = QFileInfo::exists(rdyPdfPath) && QFileInfo(rdyPdfPath).size() > 500;
        report["v094_readiness_pdf_error"] = m_sidecarError;

        runAutoPrepareStageOnCurrent(QStringLiteral("philharmonic_full"), QStringLiteral("b4"), QStringLiteral("classical_12_10_8_8_6"), true);
        waitIdle(250);
        report["v094_autoprep_error"] = m_sidecarError;
        report["v094_autoprep_score"] = m_readinessReport.value(QStringLiteral("score"), -1).toInt();
        undo();
        pump(250);

        runConvertPitchModeOnCurrent(QStringLiteral("concert"), true);
        waitIdle(250);
        report["v094_pitch_mode_error"] = m_sidecarError;
        undo();
        pump(250);

        // 6d) v0.9.5 Notation Hygiene, Portable Bowing Package (.gmbow.json), Percussion Planner (+ PDF) & Ctrl+K Command Palette
        runNotationHygieneOnCurrent(QStringLiteral("parentheses"), true);
        waitIdle(250);
        report["v095_hygiene_error"] = m_sidecarError;
        report["v095_hygiene_courtesy"] = m_hygieneReport.value(QStringLiteral("courtesy_added"), -1).toInt();
        undo();
        pump(250);

        runExportBowingTemplateOnCurrent(QStringLiteral("Berlin 2026"), QStringLiteral("Petrenko"), QStringLiteral("Concertmaster"));
        waitIdle(250);
        const QString bowPkgPath = userExportsDir() + QStringLiteral("/selftest_bowing_pkg.gmbow.json");
        report["v095_bow_export_exists"] = QFileInfo::exists(bowPkgPath) && QFileInfo(bowPkgPath).size() > 80;
        report["v095_bow_export_error"] = m_sidecarError;

        runImportBowingTemplateOnCurrent(bowPkgPath, false, true, true);
        waitIdle(250);
        report["v095_bow_import_error"] = m_sidecarError;
        report["v095_bow_import_cov"] = m_bowingTemplateReport.value(QStringLiteral("coverage_pct"), -1.0).toDouble();
        undo();
        pump(250);

        runAnalyzePercussionOnCurrent(2);
        waitIdle(250);
        report["v095_perc_error"] = m_sidecarError;
        report["v095_perc_total"] = m_percussionReport.value(QStringLiteral("total_players_incl_timpani"), -1).toInt();

        runExportPercussionPdfOnCurrent(2);
        waitIdle(250);
        const QString percPdfPath = userExportsDir() + QStringLiteral("/selftest_percussion_plan.pdf");
        report["v095_perc_pdf_exists"] = QFileInfo::exists(percPdfPath) && QFileInfo(percPdfPath).size() > 500;
        report["v095_perc_pdf_error"] = m_sidecarError;

        report["v095_cmd_palette_btn"] = (itemByName("openCommandPaletteBtn") != nullptr);
        click("openCommandPaletteBtn");
        pump(220);
        QQuickItem* palItem = itemByName("commandPaletteOverlay");
        report["v095_cmd_palette_open"] = (palItem != nullptr && palItem->isVisible());
        report["shot_v095_cmd_palette"] = grabPng("qa_v095_cmd_palette.png");
        click("closeCommandPaletteBtn");
        pump(160);
        report["v095_cmd_palette_closed"] = (palItem != nullptr && !palItem->isVisible());

        // 6e) v0.9.6 Conductor Structural & Timing Roadmap (+ PDF), String Bowing Auditor & Enharmonic Simplifier
        runConductorRoadmapOnCurrent(24);
        waitIdle(250);
        report["v096_roadmap_error"] = m_sidecarError;
        report["v096_roadmap_bars"] = m_conductorRoadmapReport.value(QStringLiteral("total_bars"), -1).toInt();

        runExportConductorRoadmapPdfOnCurrent(24);
        waitIdle(250);
        const QString roadmapPdfPath = userExportsDir() + QStringLiteral("/selftest_conductor_roadmap.pdf");
        report["v096_roadmap_pdf_exists"] = QFileInfo::exists(roadmapPdfPath) && QFileInfo(roadmapPdfPath).size() > 500;
        report["v096_roadmap_pdf_error"] = m_sidecarError;

        runAuditStringBowingsOnCurrent(false, true);
        waitIdle(250);
        report["v096_bow_audit_error"] = m_sidecarError;
        report["v096_bow_audit_parts"] = m_bowingAuditReport.value(QStringLiteral("string_parts_audited"), -1).toInt();

        runAuditStringBowingsOnCurrent(true, true);
        waitIdle(250);
        report["v096_bow_autofix_error"] = m_sidecarError;

        runSimplifyEnharmonicsOnCurrent(true, true);
        waitIdle(250);
        report["v096_enharmonic_error"] = m_sidecarError;
        report["v096_enharmonic_keys"] = m_enharmonicReport.value(QStringLiteral("keys_simplified"), -1).toInt();
        undo();
        pump(250);

        // 6f) v0.9.7 Playability & Wind Breath Auditor, Part-to-Score Back-Propagator & Concert Program PDF
        runAuditPlayabilityOnCurrent(12.0, false, true);
        waitIdle(250);
        report["v097_playability_error"] = m_sidecarError;
        report["v097_playability_parts"] = m_playabilityReport.value(QStringLiteral("parts_audited"), -1).toInt();

        runAuditPlayabilityOnCurrent(12.0, true, true);
        waitIdle(250);
        report["v097_playability_breaths_error"] = m_sidecarError;

        if (!batchFile1.isEmpty()) {
            runBackpropPartToScoreOnCurrent(batchFile1, QStringLiteral("P1"), QStringLiteral("bowings_and_dynamics"), false, true);
            waitIdle(250);
            report["v097_backprop_error"] = m_sidecarError;
            report["v097_backprop_matched"] = m_backpropReport.value(QStringLiteral("measures_matched"), -1).toInt();
        }
        if (!batchFile1.isEmpty() && !batchFile2.isEmpty()) {
            runExportConcertProgramPdf(QStringList{ batchFile1, batchFile2 }, QStringLiteral("Berlin Phil Gala"), 1, 20, QStringLiteral("classical_12_10_8_8_6"));
            waitIdle(250);
            const QString progPdfPath = userExportsDir() + QStringLiteral("/selftest_concert_program.pdf");
            report["v097_program_pdf_exists"] = QFileInfo::exists(progPdfPath) && QFileInfo(progPdfPath).size() > 500;
            report["v097_program_pdf_error"] = m_sidecarError;
        }

        // 6g) v0.9.8 Woodwind Doubling & Brass Mute Auditor + Prep Cues + Cue Sheet PDF, Score->Part Errata Auto-Fix & Click-Track MIDI
        runAuditDoublingMutesOnCurrent(false, false, true);
        waitIdle(250);
        report["v098_doubling_error"] = m_sidecarError;
        report["v098_doubling_status"] = m_doublingMuteReport.value(QStringLiteral("status")).toString();

        runAuditDoublingMutesOnCurrent(true, false, true);
        waitIdle(250);
        report["v098_doubling_prep_error"] = m_sidecarError;

        runExportDoublingMutePdfOnCurrent();
        waitIdle(250);
        const QString dblPdfPath = userExportsDir() + QStringLiteral("/selftest_doubling_mute_sheet.pdf");
        report["v098_doubling_pdf_exists"] = QFileInfo::exists(dblPdfPath) && QFileInfo(dblPdfPath).size() > 500;
        report["v098_doubling_pdf_error"] = m_sidecarError;

        if (!batchFile1.isEmpty()) {
            runApplyErrataFixesOnCurrent(batchFile1, QStringLiteral("P1"), QStringLiteral("rehearsal_mark,time_signature,key_signature,tempo,dynamics"), false, true);
            waitIdle(250);
            report["v098_errata_fix_error"] = m_sidecarError;
            report["v098_errata_fix_compared"] = m_errataFixReport.value(QStringLiteral("measures_compared"), -1).toInt();
        }

        runExportClickTrackMidiOnCurrent(1, true, true);
        waitIdle(250);
        const QString clickMidPath = userExportsDir() + QStringLiteral("/selftest_click_track.mid");
        report["v098_click_midi_exists"] = QFileInfo::exists(clickMidPath) && QFileInfo(clickMidPath).size() > 40;
        report["v098_click_midi_clicks"] = m_clickTrackReport.value(QStringLiteral("total_clicks"), -1).toInt();
        report["v098_click_midi_error"] = m_sidecarError;

        // 6h) v0.9.9 Multi-Measure Rest & Tacet Optimizer, State-Carrying Excerpt Extractor, Library Manifest PDF & Tour Archive ZIP
        runOptimizeMultirestsOnCurrent(2, 16, true, true);
        waitIdle(250);
        report["v099_multirest_error"] = m_sidecarError;
        report["v099_multirest_parts"] = m_multirestReport.value(QStringLiteral("parts_processed"), -1).toInt();

        runExtractExcerptOnCurrent(2, 5, QStringLiteral("P1"), true, QStringLiteral("QA Audition Excerpt"), 0);
        waitIdle(250);
        const QString excXmlPath = userExportsDir() + QStringLiteral("/selftest_excerpt.musicxml");
        report["v099_excerpt_exists"] = QFileInfo::exists(excXmlPath) && QFileInfo(excXmlPath).size() > 200;
        report["v099_excerpt_bars"] = m_excerptReport.value(QStringLiteral("bars_extracted"), -1).toInt();
        report["v099_excerpt_error"] = m_sidecarError;

        runExportLibraryManifestPdfOnCurrent(QStringLiteral("classical_12_10_8_8_6"), QStringLiteral("QA-099"), QStringLiteral("K. Petrenko"));
        waitIdle(250);
        const QString libPdfPath = userExportsDir() + QStringLiteral("/selftest_library_manifest.pdf");
        report["v099_manifest_pdf_exists"] = QFileInfo::exists(libPdfPath) && QFileInfo(libPdfPath).size() > 500;
        report["v099_manifest_pdf_error"] = m_sidecarError;

        runExportTourArchiveZipOnCurrent(QStringLiteral("classical_12_10_8_8_6"), QStringLiteral("QA-099"), QStringLiteral("K. Petrenko"), true);
        waitIdle(350);
        const QString tourZipPath = userExportsDir() + QStringLiteral("/selftest_tour_archive.zip");
        report["v099_tour_zip_exists"] = QFileInfo::exists(tourZipPath) && QFileInfo(tourZipPath).size() > 500;
        report["v099_tour_zip_parts"] = m_tourArchiveReport.value(QStringLiteral("part_count"), -1).toInt();
        report["v099_tour_zip_error"] = m_sidecarError;

        // 6i) v1.0.0 Berlin Philharmonic Multi-Movement Full-Set Part-Book Publisher
        if (!batchFile1.isEmpty() && !batchFile2.isEmpty()) {
            runPublishPartBooks(
                QStringList{ batchFile1, batchFile2 },
                QStringLiteral("b4"),
                QStringLiteral("classical_12_10_8_8_6"),
                QStringLiteral("Berlin QA Symphony"),
                QStringLiteral("J. Brahms"),
                QStringLiteral("Berliner Philharmoniker"),
                QStringLiteral("BP-QA-100"),
                false,
                true,
                false);
            waitIdle(400);
            const QString pbZipPath = userExportsDir() + QStringLiteral("/selftest_partbooks.zip");
            report["v100_partbook_zip_exists"] = QFileInfo::exists(pbZipPath) && QFileInfo(pbZipPath).size() > 500;
            report["v100_partbook_stands"] = m_partbookReport.value(QStringLiteral("stands_published"), -1).toInt();
            report["v100_partbook_booklets"] = m_partbookReport.value(QStringLiteral("booklets_generated"), -1).toInt();
            report["v100_partbook_error"] = m_sidecarError;
        }

        report["app_version"] = appVersion();

        // 7) Multi-Movement Batch Queue + v0.9.1/v0.9.2 Collapsible Publishing Group & Onboarding Modal Check
        if (!batchFile1.isEmpty() && !batchFile2.isEmpty()) {
            runBatchProcessQueue(QStringList{ batchFile1, batchFile2 }, QStringLiteral("optimize_page_turns"), QStringLiteral("b4"));
            waitIdle(250);
            report["batch_succeeded"] = m_batchQueueResult.value(QStringLiteral("succeeded")).toInt();
            const QString zPath = m_batchQueueResult.value(QStringLiteral("localZipPath")).toString();
            report["batch_zip_exists"] = !zPath.isEmpty() && QFileInfo::exists(zPath) && QFileInfo(zPath).size() > 100;
            report["batch_error"] = m_sidecarError;
        }

        report["publishing_toggle_found"] = (itemByName("librarianPublishingGroupToggle") != nullptr);
        report["publishing_toggle_click"] = click("librarianPublishingGroupToggle");
        pump(250);
        // v1.0.0-beta1 Publishing Sub-Category Quick-Filter Pills live verification!
        const bool fltAud = click("pubFilterAudit");
        pump(80);
        const bool fltLay = click("pubFilterLayout");
        pump(80);
        const bool fltArc = click("pubFilterArchive");
        pump(80);
        const bool fltAll = click("pubFilterAll");
        pump(120);
        report["v100b1_pub_filter_ok"] = fltAud && fltLay && fltArc && fltAll;
        report["shot_v090_librarian_light"] = grabPng("qa_v090_librarian_light.png");
        toggleTheme();
        pump(350);
        report["shot_v090_librarian_dark"] = grabPng("qa_v090_librarian_dark.png");
        toggleTheme();
        pump(200);

        setShowOnboardingModal(true);
        pump(280);
        report["onboarding_modal_visible"] = (itemByName("onboardingModal") != nullptr && itemByName("onboardingModal")->isVisible());
        report["shot_v091_onboarding"] = grabPng("qa_v091_onboarding.png");
        dismissOnboarding();
        pump(150);
        report["onboarding_dismissed_ok"] = !m_showOnboardingModal && loadOnboardingDismissed();

        writeAtomic(outDir + QStringLiteral("/v090_qa.json"), QJsonDocument(report).toJson(QJsonDocument::Indented));
        if (globalContext()) globalContext()->setCurrentProject(nullptr);
        QTimer::singleShot(300, qApp, &QCoreApplication::quit);
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_V070_V080")) {
        auto* window = findMainQQuickWindow();
        if (window) {
            window->setVisibility(QWindow::Windowed);
            pump(180);
            window->setGeometry(-24000, -24000, 1440, 880);
            pump(350);
        }
        auto waitIdle = [&](int maxSteps = 200) {
            for (int i = 0; i < maxSteps && m_sidecarBusy; ++i) pump(100);
            pump(250);
        };
        auto waitPhaseFile = [&](const QString& fname, int maxSteps = 300) -> QJsonObject {
            const QString fp = outDir + QStringLiteral("/") + fname;
            for (int i = 0; i < maxSteps && !QFileInfo::exists(fp); ++i) pump(100);
            QFile f(fp);
            if (!f.open(QIODevice::ReadOnly)) return {};
            return QJsonDocument::fromJson(f.readAll()).object();
        };

        const QString phase = qEnvironmentVariable("GM_QA_V070_PHASE").trimmed();

        // Child Phase 1: Opened OMR result score -> verify v0.8.0 Measure Confidence Heatmap + Click-to-Jump!
        if (phase == QStringLiteral("omr_child")) {
            pump(450);
            report["omr_heatmap_count"] = m_omrMeasureConfidence.size();
            report["omr_overall_conf"] = m_omrOverallConfidence;
            report["omr_compare_open"] = m_showOmrCompare;
            report["omr_heatmap_item"] = (itemByName("omrConfidenceHeatmap") != nullptr);
            report["omr_heatmap_jump"] = (itemByName("heatmap_0") != nullptr) && click("heatmap_0");
            report["shot_omr_heatmap_light"] = grabPng("qa_v080_omr_heatmap_light.png");
            writeAtomic(outDir + QStringLiteral("/qa_phase_omr.json"), QJsonDocument(report).toJson());
            QTimer::singleShot(200, qApp, &QCoreApplication::quit);
            return;
        }

        // Child Phase 2: Opened Bowings-propagated score -> verify B1 MS4 color round-trip + Light/Dark Librarian Desk + trigger Strip!
        if (phase == QStringLiteral("bowings_child")) {
            click("rail2");
            pump(200);
            click("librarianTab");
            pump(250);
            runRehearsalLayerOnCurrent(QStringLiteral("inspect"));
            waitIdle(150);
            report["rehearsal_after_ms4_roundtrip"] = m_rehearsalLayerCount;
            report["shot_librarian_light"] = grabPng("qa_v070_librarian_light.png");
            toggleTheme();
            pump(350);
            report["shot_librarian_dark"] = grabPng("qa_v070_librarian_dark.png");
            toggleTheme();
            pump(250);
            qputenv("GM_QA_V070_PHASE", "strip_child");
            runRehearsalLayerOnCurrent(QStringLiteral("strip"), QString(), false);
            report["strip_phase"] = waitPhaseFile(QStringLiteral("qa_phase_strip.json"), 350);
            writeAtomic(outDir + QStringLiteral("/qa_phase_bowings.json"), QJsonDocument(report).toJson());
            QTimer::singleShot(200, qApp, &QCoreApplication::quit);
            return;
        }

        // Child Phase 3: Opened Stripped Urtext score -> verify 0 rehearsal items + trigger Vi-de Mark!
        if (phase == QStringLiteral("strip_child")) {
            runRehearsalLayerOnCurrent(QStringLiteral("inspect"));
            waitIdle(150);
            report["rehearsal_after_strip"] = m_rehearsalLayerCount;
            report["bars_before_vide"] = m_measureCount;
            qputenv("GM_QA_V070_PHASE", "vide_mark_child");
            runVideCutOnCurrent(QStringLiteral("2-3"), QStringLiteral("mark"), QStringLiteral("A"), true, false);
            report["vide_mark_phase"] = waitPhaseFile(QStringLiteral("qa_phase_vide_mark.json"), 350);
            writeAtomic(outDir + QStringLiteral("/qa_phase_strip.json"), QJsonDocument(report).toJson());
            QTimer::singleShot(200, qApp, &QCoreApplication::quit);
            return;
        }

        // Child Phase 4: Opened Vi-de Marked score -> verify measure count preserved + trigger Vi-de Excise!
        if (phase == QStringLiteral("vide_mark_child")) {
            report["vide_mark_bars"] = m_measureCount;
            qputenv("GM_QA_V070_PHASE", "vide_excise_child");
            runVideCutOnCurrent(QStringLiteral("2-3"), QStringLiteral("excise"), QStringLiteral("A"), true, false);
            report["vide_excise_phase"] = waitPhaseFile(QStringLiteral("qa_phase_vide_excise.json"), 350);
            writeAtomic(outDir + QStringLiteral("/qa_phase_vide_mark.json"), QJsonDocument(report).toJson());
            QTimer::singleShot(200, qApp, &QCoreApplication::quit);
            return;
        }

        // Child Phase 5: Opened Vi-de Excised score -> verify surviving bar count & printed bar numbers!
        if (phase == QStringLiteral("vide_excise_child")) {
            report["vide_excise_bars_after"] = m_measureCount;
            QJsonArray printedNums;
            for (int bn : m_barNumbers) printedNums.append(bn);
            report["vide_excise_printed_numbers"] = printedNums;
            writeAtomic(outDir + QStringLiteral("/qa_phase_vide_excise.json"), QJsonDocument(report).toJson());
            QTimer::singleShot(200, qApp, &QCoreApplication::quit);
            return;
        }

        // --- Main Coordinator Process: Mode 1 Paid UI + OMR + Mode 2 Errata + Bowings Chain ---
        const QString proEndpoint = qEnvironmentVariable("GM_QA_PRO_ENDPOINT").trimmed();
        const QString proKey = qEnvironmentVariable("GM_QA_PRO_KEY").trimmed();
        const QString scanPng = qEnvironmentVariable("GM_QA_SCAN_PNG").trimmed();
        const QString errataPart = qEnvironmentVariable("GM_QA_ERRATA_PART").trimmed();

        report["mode1_click"] = click("rail1") && m_activeMode == 1;
        pump(350);
        report["only_two_omr_engines"] = (itemByName("engine_external_provider") != nullptr)
            && (itemByName("engine_homr") != nullptr)
            && (itemByName("engine_audiveris") == nullptr)
            && (itemByName("engine_handwritten_tier3") == nullptr)
            && (itemByName("engine_auto") == nullptr);

        if (!proEndpoint.isEmpty()) {
            activateOmrLicense(proEndpoint, QString());
            waitIdle(150);
            report["pro_trial_mode"] = m_omrProviderStatus.value("mode").toString();
            report["pro_trial_remaining"] = m_omrProviderStatus.value("trial_remaining").toInt();
            report["shot_mode1_pro_trial"] = grabPng("qa_v080_mode1_pro_trial.png");

            if (!proKey.isEmpty()) {
                activateOmrLicense(proEndpoint, proKey);
                waitIdle(150);
                report["pro_licensed_mode"] = m_omrProviderStatus.value("mode").toString();
                report["pro_licensed_plan"] = m_omrProviderStatus.value("plan").toString();
                report["pro_masked_key"] = m_omrProviderStatus.value("masked_key").toString();
                report["shot_mode1_pro_licensed"] = grabPng("qa_v080_mode1_pro_licensed.png");
            }

            if (!scanPng.isEmpty() && QFileInfo::exists(scanPng)) {
                setOmrInputFilePath(scanPng);
                pump(150);
                qputenv("GM_QA_V070_PHASE", "omr_child");
                runOmrScan(scanPng, QStringLiteral("external_provider"), QStringLiteral("1"), false, false);
                report["omr_phase"] = waitPhaseFile(QStringLiteral("qa_phase_omr.json"), 450);
                qunsetenv("GM_QA_V070_PHASE");
                waitIdle(100);
            }
        }

        report["mode2_click"] = click("rail2") && m_activeMode == 2;
        pump(200);
        report["librarian_tab_click"] = click("librarianTab");
        pump(250);

        if (!errataPart.isEmpty() && QFileInfo::exists(errataPart)) {
            runErrataDiffOnCurrent(errataPart, QString());
            waitIdle(150);
            report["errata_total"] = m_errataReport.value("totalCount").toInt();
            report["errata_p0"] = m_errataReport.value("p0Count").toInt();
            report["errata_p1"] = m_errataReport.value("p1Count").toInt();
            report["errata_p2"] = m_errataReport.value("p2Count").toInt();
            report["errata_jump_click"] = (itemByName("errataRow_0") != nullptr) && click("errataRow_0");
            const QString mdOut = outDir + QStringLiteral("/errata_qa.md");
            report["errata_md_exported"] = writeAtomic(mdOut, m_errataReport.value("markdown").toString().toUtf8())
                && QFileInfo(mdOut).size() > 20;
            report["shot_errata_light"] = grabPng("qa_v070_errata_light.png");
        }

        qputenv("GM_QA_V070_PHASE", "bowings_child");
        runPropagateBowingsOnCurrent(QStringLiteral("P1"), QStringList{ QStringLiteral("P2") }, QString(), true, true, false, true, true, false);
        report["bowings_phase"] = waitPhaseFile(QStringLiteral("qa_phase_bowings.json"), 600);
        qunsetenv("GM_QA_V070_PHASE");

        writeAtomic(outDir + QStringLiteral("/v070_v080_qa.json"), QJsonDocument(report).toJson(QJsonDocument::Indented));
        QTimer::singleShot(300, qApp, &QCoreApplication::quit);
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_MANUSCRIPT")) {
        // Children inherit QA variables. An imported score only verifies the result.
        if (QCoreApplication::arguments().size() > 1) {
            report["result"] = m_lastOmrOutputPath;
            report["summary"] = m_lastOmrSummary;
            report["bars"] = m_measureCount;
            report["preview"] = m_omrPreviewImagePath;
            report["compare"] = m_showOmrCompare;
            report["page_count"] = m_omrComparePages.size();
            if (m_omrComparePages.size() > 1) {
                report["mapped_second"] = m_omrPageStarts.value(1).toInt();
                report["second_page"] = click("nextScan") && m_omrComparePageIndex == 1
                    && m_omrPreviewImagePath == m_omrComparePages[1].toString();
                grabPng(QStringLiteral("second.png"));
                report["first_page"] = click("prevScan") && m_omrComparePageIndex == 0;
            }
            if (!m_scanChecks.isEmpty()) {
                const auto initialSelection = m_currentMeasure;
                auto* next = itemByName("nextCheck");
                report["checks"] = m_scanChecks.size();
                report["check_first"] = next && click("nextCheck") && next->property("checkPosition").toInt() == 0;
                if (next && m_scanChecks.size() > 1) {
                    report["check_sequence"] = click("nextCheck") && next->property("checkPosition").toInt() == 1
                        && click("previousCheck") && next->property("checkPosition").toInt() == 0;
                    auto* window = findMainQQuickWindow();
                    auto* picker = itemByName("checkPicker");
                    auto choose = [&](int key, int expected) {
                        if (!window || !picker || !click("checkPicker")) return false;
                        auto* popup = picker->property("popup").value<QObject*>();
                        if (!popup || !popup->property("visible").toBool()) return false;
                        for (int code : { key, int(Qt::Key_Return) }) {
                            for (const auto type : { QEvent::KeyPress, QEvent::KeyRelease }) {
                                QKeyEvent event(type, code, Qt::NoModifier);
                                QCoreApplication::sendEvent(window, &event);
                            }
                            pump(180);
                        }
                        return !popup->property("visible").toBool()
                            && picker->property("currentIndex").toInt() == expected
                            && next->property("checkPosition").toInt() == expected;
                    };
                    report["picker_end"] = choose(Qt::Key_End, int(m_scanChecks.size()) - 1);
                    report["picker_page"] = m_omrComparePageIndex;
                    report["picker_start"] = choose(Qt::Key_Home, 0);
                }
                report["check_last"] = next && click("previousCheck")
                    && next->property("checkPosition").toInt() == m_scanChecks.size() - 1;
                report["check_selection"] = initialSelection == m_currentMeasure;
                report["check_page"] = m_omrComparePageIndex;
                report["check_bar"] = m_scanChecks.last().toMap().value(QStringLiteral("bar")).toInt();
                auto* focus = itemByName("scanFocus");
                if (focus && focus->parentItem()) {
                    auto* canvas = focus->parentItem();
                    report["focus_bounds"] = QJsonArray{focus->x(),focus->y(),focus->width(),focus->height(),canvas->width(),canvas->height()};
                    report["focus_visible"] = focus->width()>8 && focus->height()>8 && focus->opacity()>0
                        && focus->x()>=0 && focus->y()>=0 && focus->x()+focus->width()<=canvas->width()+1
                        && focus->y()+focus->height()<=canvas->height()+1;
                }
                grabPng(QStringLiteral("check.png"));
                if (m_omrComparePageIndex > 0) click("prevScan");
            }
            grabPng(QStringLiteral("after.png"));
            if (qEnvironmentVariableIsSet("GM_QA_COMPARE_MENU")) {
                if (auto* window = findMainQQuickWindow()) {
                    window->setVisibility(QWindow::Windowed);
                    pump(250);
                    window->setGeometry(-14000, -14000, 1050, 700);
                    pump(450);
                    report["compact_hide"] = click("hideScMa") && !m_showOmrCompare;
                    report["compact_show"] = click("compactMenu") && click("menuCompare") && m_showOmrCompare;
                    report["compact_panel"] = grabPng("compact.png");
                    report["menu_hide"] = click("compactMenu") && click("menuCompare") && !m_showOmrCompare;
                }
            }
            report["roundtrip"] = QFile::copy(exportCurrentScoreTempXml(), outDir + QStringLiteral("/roundtrip.musicxml"));
            const QString saved = outDir + QStringLiteral("/draft_") + QUuid::createUuid().toString(QUuid::Id128) + QStringLiteral(".mscz");
            report["saved"] = projectFilesController() && projectFilesController()->saveProject(muse::io::path_t(saved))
                && QFileInfo(saved).size() > 0;
            writeAtomic(outDir + QStringLiteral("/import_report.json"), QJsonDocument(report).toJson());
            QTimer::singleShot(500, qApp, &QCoreApplication::quit);
            return;
        }
        const auto scan = qEnvironmentVariable("GRACEFUL_MELODY_SELFTEST_SCAN");
        handleDroppedFile(scan);
        pump(500);
        report["input"] = m_omrInputFilePath;
        const bool printed = qEnvironmentVariableIsSet("GM_QA_PRINTED");
        report["choose"] = click(printed ? QStringLiteral("engine_homr") : QStringLiteral("engine_external_provider"))
            && click(QStringLiteral("omrPage1"));
        if (qEnvironmentVariableIsSet("GM_QA_PAIRED")) {
            bool ready = click("omrPages");
            auto* field = itemByName("omrPages");
            auto* window = findMainQQuickWindow();
            if (ready && field && window) {
                for (int i = 0; i < 10 && !field->hasActiveFocus(); ++i) pump(40);
                report["field_focus"] = field->hasActiveFocus();
                report["initial_range"] = field->property("text").toString();
                auto typeKey = [&](int key, Qt::KeyboardModifiers modifiers, const QString& text) {
                    for (const auto type : { QEvent::KeyPress, QEvent::KeyRelease }) {
                        QKeyEvent event(type, key, modifiers, text);
                        QCoreApplication::sendEvent(window, &event);
                    }
                };
                if (field->hasActiveFocus()) {
                    typeKey(Qt::Key_A, Qt::ControlModifier, {});
                    typeKey(Qt::Key_1, Qt::NoModifier, "1");
                    typeKey(Qt::Key_Minus, Qt::NoModifier, "-");
                    typeKey(Qt::Key_2, Qt::NoModifier, "2");
                    pump(180);
                }
                report["typed_range"] = field->property("text").toString();
            }
            report["pair"] = ready && field && report["field_focus"].toBool()
                && report["initial_range"].toString() == "1" && report["typed_range"].toString() == "1-2";
            if (!report["pair"].toBool() || qEnvironmentVariableIsSet("GM_QA_RANGE_ONLY")) {
                grabPng(QStringLiteral("range.png"));
                writeAtomic(outDir + "/selftest_report.json", QJsonDocument(report).toJson());
                QTimer::singleShot(220, qApp, &QCoreApplication::quit);
                return;
            }
        }
        grabPng(QStringLiteral("before.png"));
        report["start"] = click(QStringLiteral("scanNow"));
        for (int i = 0; i < 180 && m_sidecarBusy && (m_omrActiveJobId.isEmpty() || m_omrProgress < 10); ++i) pump(100);
        const auto firstJob = m_omrActiveJobId;
        report["first_job"] = firstJob;
        report["cancel"] = !firstJob.isEmpty() && click(QStringLiteral("cancelScan"));
        for (int i = 0; i < 100 && m_sidecarBusy; ++i) pump(100);
        report["cancel_message"] = m_sidecarMessage;
        report["cancelled"] = !m_sidecarBusy && m_lastOmrOutputPath.isEmpty() && m_sidecarError.isEmpty() && !firstJob.isEmpty();
        pump(500);
        report["retry"] = !m_sidecarBusy && click(QStringLiteral("scanNow"));
        for (int i = 0; i < 100 && m_sidecarBusy && m_omrActiveJobId.isEmpty(); ++i) pump(100);
        report["next_job"] = m_omrActiveJobId;
        grabPng(QStringLiteral("scanning.png"));
        for (int i = 0; i < (printed ? 2700 : 1200) && m_sidecarBusy; ++i) pump(100);
        for (int i = 0; i < 200 && !m_lastOmrOutputPath.isEmpty()
             && !QFileInfo::exists(outDir + QStringLiteral("/import_report.json")); ++i) pump(100);
        report["result"] = m_lastOmrOutputPath;
        report["summary"] = m_lastOmrSummary;
        report["error"] = m_sidecarError;
        writeAtomic(outDir + QStringLiteral("/selftest_report.json"), QJsonDocument(report).toJson());
        QTimer::singleShot(500, qApp, &QCoreApplication::quit);
        return;
    }
    if (qEnvironmentVariableIsSet("GM_QA_ORCHESTRA")) {
        auto notation = globalContext()->currentNotation();
        Score* score = notation ? notation->elements()->msScore() : nullptr;
        if (score && score->nstaves() >= 2 && score->nmeasures() >= 4) {
            auto snapshot = [this, outDir](const QString& key) {
                return QFile::copy(exportCurrentScoreTempXml(), outDir + QStringLiteral("/") + key + QStringLiteral(".musicxml"));
            };
            report[QStringLiteral("original")] = snapshot(QStringLiteral("original"));
            if (qEnvironmentVariableIsSet("GM_QA_PICKUP")) {
                auto noteScope = [&](const QString& file, bool result) {
                    report[file + "_clicked"] = result;
                    report[file + "_undo"] = m_canUndo;
                    report[file] = result && m_canUndo && snapshot(file);
                    report[file + "_status"] = m_statusBanner;
                    if (m_canUndo) undo();
                    notation->interaction()->clearSelection();
                    refreshScoreState();
                    pump(260);
                    QJsonArray scopes;
                    for (const auto* peer : activeInstances()) {
                        if (peer) scopes.append(peer->m_selectedStartBar);
                    }
                    report[file + "_peers_after_clear"] = scopes;
                };
                score->deselectAll();
                refreshScoreState();
                report["marks"] = QJsonArray::fromVariantList(m_rehearsalMarks);
                auto* studio = itemByName("qaStudioRoot");
                report["choose_part"] = studio && click("part_1") && studio->property("selectedStaffIndex").toInt() == 1;
                noteScope("all_second", click("preset_M2"));
                report["choose_all"] = studio && click("part_all") && studio->property("selectedStaffIndex").toInt() == -1;
                noteScope("all_pitches", click("preset_P8"));
                noteScope("all_clefs", click("clef_alto") && click("apClefMa"));
                noteScope("named_range", applyIntervalTranspose("M2", "B", 1, false));
                noteScope("pickup_only", applyIntervalTranspose("M2", "0", 1, false));
                noteScope("first_bar", applyIntervalTranspose("M2", "1", 1, false));
                noteScope("tail_range", applyIntervalTranspose("M2", "4-5", 1, false));
                const bool jumped = click("rehearsal_A");
                auto* selected = notation->interaction()->selectedMeasure();
                report["jump_A"] = jumped && selected && selected->measureIndex() == 1;
                noteScope("marked_first", click("mark_ff"));
                report["jump_C"] = click("rehearsal_C") && notation->interaction()->selectedMeasure()
                    && notation->interaction()->selectedMeasure()->measureIndex() == 5;
                score->deselectAll();
                score->select(score->firstMeasure(), SelectType::RANGE, 1);
                refreshScoreState();
                report["pickup_label"] = selectionRangeLabel();
                noteScope("pickup_selection", applyIntervalTranspose("M2", QString(), -1, false));
                report["validation_click"] = click("rvMa");
                for (int i = 0; i < 60 && m_rustValidating; ++i) pump(100);
                pump(350);
                report["validation_rows"] = QJsonArray::fromVariantList(m_validationIssues);
                report["validation_jump"] = !m_validationIssues.isEmpty() && click("issue_0")
                    && notation->interaction()->selectedMeasure()
                    && notation->interaction()->selectedMeasure()->measureIndex() == 3;
                noteScope("marked_issue", click("mark_ff"));
            }
            Measure* second = score->firstMeasure()->nextMeasure();
            score->deselectAll();
            score->select(second, SelectType::RANGE, 1);
            score->select(second->nextMeasure(), SelectType::RANGE, 1);
            refreshScoreState();
            report[QStringLiteral("range")] = selectionRangeLabel();
            report[QStringLiteral("transpose")] = applyIntervalTranspose(QStringLiteral("M2"), QString(), -1, false);
            report[QStringLiteral("selected")] = snapshot(QStringLiteral("selected"));
            undo();
            score->deselectAll();
            auto* segment = second->first(SegmentType::ChordRest);
            if (segment) segment = segment->next(SegmentType::ChordRest);
            if (segment && segment->element(staff2track(1))) {
                score->select(segment->element(staff2track(1)), SelectType::SINGLE, 1);
                report[QStringLiteral("dynamic")] = insertQuickMarking(QStringLiteral("ff"));
                report[QStringLiteral("marked")] = snapshot(QStringLiteral("marked"));
                undo();
            }
            report[QStringLiteral("final_clef")] = applyClefConversion(QStringLiteral("alto"), 0, QStringLiteral("4"), 1);
            report[QStringLiteral("last")] = snapshot(QStringLiteral("last"));
            undo();
            report[QStringLiteral("undo")] = snapshot(QStringLiteral("undo"));
            report[QStringLiteral("orchestra")] = grabPng(QStringLiteral("verified_v050_orchestra.png"));
        }
        // Exercise the normal save/close path. Importing XML creates an unsaved project.
        const QString saved = outDir + QStringLiteral("/orchestra_") + QUuid::createUuid().toString(QUuid::Id128) + QStringLiteral(".mscz");
        report[QStringLiteral("saved_mscz")] = projectFilesController()
            && projectFilesController()->saveProject(muse::io::path_t(saved)) && QFileInfo(saved).size() > 0;
        writeAtomic(outDir + QStringLiteral("/selftest_report.json"), QJsonDocument(report).toJson());
        QTimer::singleShot(500, qApp, &QCoreApplication::quit);
        return;
    }

    // 1. Capture Default Warm Ivory + Charcoal Chrome Unified 丝竹雅韵 v0.5.0 Main View
    report[QStringLiteral("shot_unified_light")] = grabPng(QStringLiteral("verified_v050_main.png"));
    report[QStringLiteral("soundfont_dir_registered")] = ensureUserSoundFontDirRegistered();

    // 1a. Verify responsive narrow-laptop layout (1280x800, equivalent to 1080p @ 150% DPI!)
    if (QQuickWindow* qw = findMainQQuickWindow()) {
        const auto prevVis = qw->visibility();
        if (prevVis == QWindow::Maximized || prevVis == QWindow::FullScreen) {
            qw->setVisibility(QWindow::Windowed);
            pump(250);
        }
        qw->setGeometry(-14000, -14000, 1280, 800);
        pump(450);
        report[QStringLiteral("narrow_width")] = qw->width();
        report[QStringLiteral("narrow_height")] = qw->height();
        report[QStringLiteral("shot_narrow_1280")] = grabPng(QStringLiteral("verified_v050_narrow_1280.png"));
        qw->setGeometry(-14000, -14000, 1050, 700);
        pump(400);
        report[QStringLiteral("english_click")] = itemByName(QStringLiteral("languagePicker")) != nullptr && (toggleLanguage(), !isZhLang());
        report[QStringLiteral("shot_min_english")] = grabPng(QStringLiteral("verified_v050_english.png"));
        QJsonObject bounds;
        std::function<void(QQuickItem*)> measure = [&](QQuickItem* item) {
            const QString key = item->objectName();
            if (item->isVisible() && (key == QStringLiteral("studioPanel") || key == QStringLiteral("closeWindowButton"))) {
                bounds[key] = item->mapToScene(QPointF(item->width(), 0)).x();
            }
            for (auto* child : item->childItems()) measure(child);
        };
        measure(qw->contentItem());
        bounds[QStringLiteral("window")] = qw->width();
        report[QStringLiteral("narrow_bounds")] = bounds;
        if (!isZhLang()) toggleLanguage();

        // 1a-2. Verify MacBook Pro 16" viewport (1728x992): Two-Page fit + Studio Panel collapse/expand geometry
        qw->setGeometry(-14000, -14000, 1728, 992);
        pump(350);
        triggerZoomTwoPages();
        pump(350);
        auto itemRect = [&](const QString& name) -> QRectF {
            auto* it = itemByName(name);
            return it ? it->mapRectToScene(it->boundingRect()) : QRectF();
        };
        const QRectF notationBefore = itemRect(QStringLiteral("MainNotationView"));
        const QRectF studioBefore = itemRect(QStringLiteral("studioPanel"));
        report[QStringLiteral("shot_macbook_1728_twopages")] = grabPng(QStringLiteral("verified_v050_macbook_1728_twopages.png"));
        const bool collapsedClick = click(QStringLiteral("collapseStudioPanelBtn"))
            && !m_studioPanelVisible
            && itemByName(QStringLiteral("studioPanel")) == nullptr
            && itemByName(QStringLiteral("expandStudioPanelBtn")) != nullptr;
        pump(320);
        const QRectF notationCollapsed = itemRect(QStringLiteral("MainNotationView"));
        report[QStringLiteral("shot_macbook_1728_collapsed")] = grabPng(QStringLiteral("verified_v050_macbook_1728_collapsed.png"));
        const bool expandedClick = click(QStringLiteral("expandStudioPanelBtn"))
            && m_studioPanelVisible
            && itemByName(QStringLiteral("studioPanel")) != nullptr;
        pump(250);
        const QRectF studioAfter = itemRect(QStringLiteral("studioPanel"));
        report[QStringLiteral("studio_panel_collapse_expand_ok")] = collapsedClick
            && expandedClick
            && studioBefore.width() >= 296.0
            && notationCollapsed.width() > notationBefore.width() + 250.0
            && studioAfter.width() >= 296.0
            && studioAfter.height() > 200.0
            && studioAfter.right() <= qw->width() + 1.0;

        // 1a-3. Live pixel-overflow audit across Modes 0, 1, 2 (Split + Rehearsal + Publishing), 3, 4 on 1728x992 (zero squeezed button text!)
        QJsonArray overflowHits;
        int scannedButtonTexts = 0;
        auto scanButtonOverflows = [&](const QString& tag) {
            auto* sp = itemByName(QStringLiteral("studioPanel"));
            if (!sp) return;
            std::function<void(QQuickItem*)> walk = [&](QQuickItem* node) {
                if (!node || !node->isVisible()) return;
                if (node->inherits("QQuickText") && node->parentItem()
                    && node->parentItem()->inherits("QQuickRectangle")
                    && node->parentItem()->width() >= 28.0) {
                    ++scannedButtonTexts;
                    const double pw = node->property("paintedWidth").toDouble();
                    const double ph = node->property("paintedHeight").toDouble();
                    const double parentW = node->parentItem()->width();
                    const double parentH = node->parentItem()->height();
                    const bool clipped = node->parentItem()->clip() || node->clip();
                    const int elideMode = node->property("elide").toInt();
                    const int wrapMode = node->property("wrapMode").toInt();
                    if (pw > parentW + 1.5 && !clipped) {
                        overflowHits.append(QStringLiteral("%1|%2|pw=%3>w=%4")
                            .arg(tag, node->property("text").toString().left(40))
                            .arg(pw, 0, 'f', 1).arg(parentW, 0, 'f', 1));
                    } else if (pw > parentW + 1.5) {
                        if (elideMode == static_cast<int>(Qt::ElideNone)
                            && wrapMode == static_cast<int>(QTextOption::NoWrap)) {
                            overflowHits.append(QStringLiteral("%1|CLIP_W|%2|pw=%3>w=%4")
                                .arg(tag, node->property("text").toString().left(40))
                                .arg(pw, 0, 'f', 1).arg(parentW, 0, 'f', 1));
                        }
                    }
                    if (parentH >= 16.0 && ph > parentH + 1.5) {
                        overflowHits.append(QStringLiteral("%1|CLIP_H|%2|ph=%3>h=%4")
                            .arg(tag, node->property("text").toString().left(40))
                            .arg(ph, 0, 'f', 1).arg(parentH, 0, 'f', 1));
                    }
                }
                for (auto* c : node->childItems()) walk(c);
            };
            walk(sp);
        };
        scanButtonOverflows(QStringLiteral("mode0"));
        setActiveMode(1);
        pump(250);
        scanButtonOverflows(QStringLiteral("mode1"));
        report[QStringLiteral("shot_macbook_1728_mode1")] = grabPng(QStringLiteral("verified_v050_macbook_1728_mode1.png"));
        setActiveMode(2);
        pump(250);
        scanButtonOverflows(QStringLiteral("mode2_split"));
        click(QStringLiteral("librarianTab"));
        pump(250);
        scanButtonOverflows(QStringLiteral("mode2_lib"));
        report[QStringLiteral("shot_macbook_1728_mode2_lib")] = grabPng(QStringLiteral("verified_v050_macbook_1728_mode2_lib.png"));
        click(QStringLiteral("librarianPublishingGroupToggle"));
        pump(250);
        scanButtonOverflows(QStringLiteral("mode2_pub"));
        report[QStringLiteral("shot_macbook_1728_mode2_pub")] = grabPng(QStringLiteral("verified_v050_macbook_1728_mode2_pub.png"));
        click(QStringLiteral("librarianRehearsalGroupToggle"));
        click(QStringLiteral("splitToolsTab"));
        setActiveMode(3);
        pump(200);
        scanButtonOverflows(QStringLiteral("mode3"));
        setActiveMode(4);
        pump(200);
        scanButtonOverflows(QStringLiteral("mode4"));
        setActiveMode(0);
        pump(200);
        report[QStringLiteral("button_overflow_scanned_count")] = scannedButtonTexts;
        report[QStringLiteral("button_overflow_count")] = overflowHits.size();
        report[QStringLiteral("button_overflows")] = overflowHits;

        triggerZoomReset();

        qw->setGeometry(-14000, -14000, 1920, 1080);
        pump(450);
    }

    // 1b. Test Quick Native A4 PDF export (< 200ms directly from C++ memory!)
    {
        const QString testPdf = outDir + QStringLiteral("/verified_v050_quick_export.pdf");
        QFile::remove(testPdf);
        const bool pdfOk = exportCurrentScorePdfTo(testPdf);
        report[QStringLiteral("quick_pdf_ok")] = pdfOk && QFileInfo::exists(testPdf) && QFileInfo(testPdf).size() > 5000;
        report[QStringLiteral("quick_pdf_ms")] = m_lastEditLatencyMs;
        report[QStringLiteral("quick_pdf_bytes")] = QFileInfo(testPdf).size();
    }

    // 1c. Test Custom Handwritten Symbol CRUD & Diagnostics Zip Bundle!
    {
        const int beforeSym = m_customSymbols.size();
        const bool addedSym = addCustomSymbol(QStringLiteral("qa_mitD"), QStringLiteral("con sord."), QStringLiteral("加弱音器QA"), QStringLiteral("German"));
        const QString addedId = (!m_customSymbols.isEmpty()) ? m_customSymbols.last().toMap().value(QStringLiteral("id")).toString() : QString();
        const bool deletedSym = addedSym && m_customSymbols.size() == beforeSym + 1 && !addedId.isEmpty() && deleteCustomSymbol(addedId);
        report[QStringLiteral("custom_symbol_crud_ok")] = addedSym && deletedSym && (m_customSymbols.size() == beforeSym);

        const QString diagZip = exportDiagnosticsBundle();
        report[QStringLiteral("diagnostics_zip_ok")] = !diagZip.isEmpty() && QFileInfo::exists(diagZip) && QFileInfo(diagZip).size() > 200;
        report[QStringLiteral("diagnostic_archive")] = diagZip;
        report[QStringLiteral("extension_packs_count")] = m_extensionPacks.size();
        report[QStringLiteral("recent_scores_count")] = m_recentScores.size();
    }

    // 2. Benchmark real in-memory C++20 score operations (< 30ms target!)
    QJsonObject bench;
    auto snapshot = [this, outDir](const QString& fileName) {
        return QFile::copy(exportCurrentScoreTempXml(), outDir + QStringLiteral("/") + fileName);
    };
    {
        LOGI() << "[GM-SELFTEST] step 2a: applyClefConversion bass";
        bench[QStringLiteral("reject_missing_bar")] = !applyIntervalTranspose(QStringLiteral("M2"), QStringLiteral("999999"), -1, false);
        bench[QStringLiteral("reject_missing_part")] = !applyClefConversion(QStringLiteral("bass"), 0, QStringLiteral("1"), 999999);

        bench[QStringLiteral("original_xml")] = snapshot(QStringLiteral("original.musicxml"));
        const bool ok1 = applyClefConversion(QStringLiteral("bass"), 0, QString(), -1);
        bench[QStringLiteral("clef_bass_ok")] = ok1;
        bench[QStringLiteral("clef_bass_ms")] = m_lastEditLatencyMs;

        LOGI() << "[GM-SELFTEST] step 2b: applyClefConversion treble B +8va";
        const bool ok2 = applyClefConversion(QStringLiteral("treble"), 1, QStringLiteral("B"), -1);
        bench[QStringLiteral("clef_xml")] = snapshot(QStringLiteral("clef.musicxml"));
        bench[QStringLiteral("clef_treble_B_8va_ok")] = ok2;
        bench[QStringLiteral("clef_treble_B_8va_ms")] = m_lastEditLatencyMs;

        LOGI() << "[GM-SELFTEST] step 2c: applyIntervalTranspose M2";
        const bool ok3 = applyIntervalTranspose(QStringLiteral("M2"), QString(), -1, true);
        bench[QStringLiteral("transpose_xml")] = snapshot(QStringLiteral("transposed.musicxml"));
        bench[QStringLiteral("transpose_M2_ok")] = ok3;
        bench[QStringLiteral("transpose_M2_ms")] = m_lastEditLatencyMs;

        LOGI() << "[GM-SELFTEST] step 2d: jumpToMeasure(10) + insertQuickMarking pizz/ff";
        jumpToMeasure(10);
        bench[QStringLiteral("jump_measure_ms")] = m_lastEditLatencyMs;

        const bool ok4 = insertQuickMarking(QStringLiteral("pizz."));
        bench[QStringLiteral("marking_pizz_ok")] = ok4;
        bench[QStringLiteral("marking_pizz_ms")] = m_lastEditLatencyMs;

        const bool ok5 = insertQuickMarking(QStringLiteral("ff"));
        bench[QStringLiteral("marking_ff_ok")] = ok5;
        bench[QStringLiteral("marking_ff_ms")] = m_lastEditLatencyMs;
        bench[QStringLiteral("marks_xml")] = snapshot(QStringLiteral("marks.musicxml"));

        // Verify History & UndoStack state BEFORE undoing + run Rust check & screenshot!
        bench[QStringLiteral("can_undo_after_edits")] = m_canUndo;
        bench[QStringLiteral("top_undo_name")] = m_undoActionName;

        runRustTheoryCheck();
        for (int i = 0; i < 40 && m_rustValidating; ++i) {
            pump(100);
        }
        QJsonObject rustObj;
        rustObj[QStringLiteral("passed")] = m_validationPassed;
        rustObj[QStringLiteral("errors")] = m_validationErrors;
        rustObj[QStringLiteral("warnings")] = m_validationWarnings;
        rustObj[QStringLiteral("elapsed_ms")] = m_rustElapsedMs;
        rustObj[QStringLiteral("summary")] = m_validationSummary;
        report[QStringLiteral("rust_validation")] = rustObj;
        broadcastStateToAllInstances(this);
        report[QStringLiteral("shot_after_edits_and_rust")] = grabPng(QStringLiteral("verified_v050_after_edits_rust.png"));

        // Capture History tab right inside unified right pane!
        report[QStringLiteral("history_click")] = click(QStringLiteral("history")) && m_showHistoryTab;
        if (!m_showHistoryTab) setShowHistoryTab(true);
        pump(350);
        report[QStringLiteral("shot_history_tab")] = grabPng(QStringLiteral("verified_v050_history_tab.png"));
        setShowHistoryTab(false);

        LOGI() << "[GM-SELFTEST] step 2e: undo x5 + redo + undo";
        double undoSum = 0.0;
        for (int i = 0; i < 5; ++i) {
            undo();
            undoSum += m_lastEditLatencyMs;
        }
        bench[QStringLiteral("undo_avg_ms")] = undoSum / 5.0;
        bench[QStringLiteral("undo_xml")] = snapshot(QStringLiteral("undo.musicxml"));
        bench[QStringLiteral("can_redo_after_undo")] = m_canRedo;

        redo();
        bench[QStringLiteral("redo_ms")] = m_lastEditLatencyMs;
        undo();
        LOGI() << "[GM-SELFTEST] step 2 done!";
    }
    report[QStringLiteral("benchmarks")] = bench;

    auto typeField = [&](const QString& name, const QString& text) {
        if (!click(name)) return false;
        auto* field = itemByName(name);
        if (!field || !field->hasActiveFocus()) return false;
        QKeyEvent select(QEvent::KeyPress, Qt::Key_A, Qt::ControlModifier);
        QCoreApplication::sendEvent(findMainQQuickWindow(), &select);
        QKeyEvent input(QEvent::KeyPress, Qt::Key_unknown, Qt::NoModifier, text);
        QCoreApplication::sendEvent(findMainQQuickWindow(), &input);
        pump(80);
        return field->property("text").toString() == text;
    };
    auto uiValue = [&](const char* key) {
        auto* root = itemByName(QStringLiteral("qaStudioRoot"));
        return root ? root->property(key) : QVariant();
    };
    if (qEnvironmentVariableIsSet("GM_QA_MATRIX")) {
        QJsonObject checks;
        auto toggle = [&](const QString& key) {
            auto* box = itemByName(key);
            if (!box || !box->property("checked").isValid()) return false;
            const bool initial = box->property("checked").toBool();
            return click(key) && box->property("checked").toBool() != initial
                && click(key) && box->property("checked").toBool() == initial;
        };
        checks["mark_base"] = snapshot("marks_base.musicxml");
        for (const auto& word : QStringList { "pizz.", "arco", "div.", "unis.", "rit.", "a tempo",
                                              "con sord.", "sul G", "pp", "p", "mp", "mf", "f", "ff" }) {
            const auto key = "mark_" + word;
            checks[key] = !m_canUndo && click(key) && m_canUndo && snapshot(key + ".musicxml");
            if (m_canUndo) undo();
        }
        checks["range"] = typeField("scopeRangeInput", "11-14");
        if (itemByName("part_0")) {
            checks["one_part"] = click("part_0") && uiValue("selectedStaffIndex").toInt() == 0;
            checks["all_parts"] = click("part_all") && uiValue("selectedStaffIndex").toInt() == -1;
        }
        checks["keys"] = toggle("keysChk");
        for (const auto& code : QStringList { "P8", "-P8", "M2", "-M2", "P5", "-m3" }) {
            const auto key = "preset_" + code;
            checks[key] = !m_canUndo && click(key) && m_canUndo && itemByName("intInput")
                && itemByName("intInput")->property("text").toString() == code && snapshot(key + ".musicxml");
            if (m_canUndo) undo();
        }
        for (const int octave : { 1, -1, 0 }) {
            const auto key = QStringLiteral("octave_%1").arg(octave);
            checks[key] = click(key) && uiValue("selectedOctave").toInt() == octave;
        }
        for (const auto& clef : QStringList { "bass", "alto", "tenor", "treble_8va", "treble_8vb", "treble" }) {
            const auto key = "clef_" + clef;
            checks[key] = click(key) && uiValue("selectedClef").toString() == clef && click("apClefMa")
                && snapshot(key + ".musicxml");
            if (m_canUndo) undo();
        }
        checks["unchanged"] = snapshot("matrix_end.musicxml");
        checks["scanner"] = click("rail1") && m_activeMode == 1;
        for (const auto& id : QStringList { "external_provider", "homr" }) {
            checks["engine_" + id] = click("engine_" + id) && uiValue("omrEngine").toString() == id;
            if (id == "external_provider") {
                checks[id + "_options"] = !itemByName("pencChk") && !itemByName("sglChk");
            }
        }
        for (const auto& pages : QStringList { "1-3", "1", "" }) {
            const auto key = "omrPage" + pages;
            checks[key] = click(key) && itemByName("omrPages") && itemByName("omrPages")->property("text").toString() == pages;
        }
        for (const auto& key : QStringList { "pencChk", "sglChk" }) checks[key] = toggle(key);
        checks["parts"] = click("rail2") && m_activeMode == 2;
        for (const auto& key : QStringList { "dvChk", "mrChk", "ptChk", "osChk" }) checks[key] = toggle(key);
        m_sidecarBusy = true;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        for (const auto& name : QStringList { "dvChk", "mrChk", "ptChk", "osChk", "mgTitle", "pkMgMa" }) {
            auto* item = itemByName(name);
            checks["locked_" + name] = item && item->property("enabled").isValid() && !item->property("enabled").toBool();
        }
        m_sidecarBusy = false;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        grabPng("matrix_parts.png");
        report["matrix"] = checks;
        writeAtomic(outDir + QStringLiteral("/matrix.json"), QJsonDocument(report).toJson());
        QTimer::singleShot(300, qApp, &QCoreApplication::quit);
        return;
    }
    report["click_scope"] = typeField("scopeRangeInput", "11-14");
    report["click_bass"] = click("clef_bass") && uiValue("selectedClef").toString() == "bass"
        && click("apClefMa") && m_canUndo && snapshot("ui_bass.musicxml");
    if (m_canUndo) report["click_undo"] = click("uMa") && m_canRedo;
    if (m_canRedo) report["click_redo"] = click("rMa") && m_canUndo;
    if (m_canUndo) undo();
    report["click_range_transpose"] = typeField("intInput", "M2") && click("apTrMa") && m_canUndo && snapshot("ui_transpose.musicxml");
    if (m_canUndo) undo();
    report["click_clear_range"] = click("clrScMa") && itemByName("scopeRangeInput") && itemByName("scopeRangeInput")->property("text").toString().isEmpty();
    report["click_ff"] = click("mark_ff") && m_canUndo && snapshot("ui_ff.musicxml");
    if (m_canUndo) undo();
    report["click_validate"] = click("rvMa");
    for (int i = 0; i < 60 && m_rustValidating; ++i) pump(100);
    report["click_validation_result"] = m_validationSummary;
    const int oldSymbols = m_customSymbols.size();
    report["click_symbol_add"] = click("rail4") && typeField("csRaw", "QAarc") && typeField("csCan", "arco")
        && typeField("csZh", "弓奏") && click("addSymMa") && m_customSymbols.size() == oldSymbols + 1;
    report["click_symbol_remove"] = click("remove_QAarc") && m_customSymbols.size() == oldSymbols;
    QJsonArray railClicks;
    for (int mode : { 1, 2, 3, 4, 0, 2 }) {
        railClicks.append(click(QStringLiteral("rail%1").arg(mode)) && m_activeMode == mode);
    }
    report[QStringLiteral("rail_clicks")] = railClicks;
    const bool clickedSplit = click(QStringLiteral("splitCurrent")) && (m_sidecarBusy || !m_splitPartItems.isEmpty());
    report[QStringLiteral("split_click")] = clickedSplit;
    if (!clickedSplit) runSplitCurrentScore(false, true, true);
    for (int i = 0; i < 200 && m_sidecarBusy; ++i) pump(100);
    report[QStringLiteral("split_count")] = m_splitPartItems.size();
    report[QStringLiteral("split_error")] = m_sidecarError;
    report[QStringLiteral("sidecar_port")] = sharedSidecar().port;
    if (!m_sidecarBusy) {
        const bool clickedJp = click(QStringLiteral("rail3")) && click(QStringLiteral("convertJianpu"));
        report[QStringLiteral("jianpu_click")] = clickedJp;
        if (!clickedJp) runJianpuFromCurrent(QStringLiteral("movable"), 0);
        for (int i = 0; i < 150 && m_sidecarError.isEmpty() && m_lastJianpuPdfPath.isEmpty(); ++i) pump(100);
        report[QStringLiteral("jianpu_pdf")] = m_lastJianpuPdfPath;
        report[QStringLiteral("jianpu_error")] = m_sidecarError;
        const QString movablePdf = m_lastJianpuPdfPath;
        report["click_fixed"] = click("jpFixMa");
        for (int i = 0; i < 180 && m_sidecarError.isEmpty() && (m_lastJianpuPdfPath.isEmpty()
             || m_lastJianpuPdfPath == movablePdf || m_jianpuPreviewPath.isEmpty() || !itemByName("showJp")); ++i) pump(100);
        pump(120);
        report["fixed_pdf"] = m_lastJianpuPdfPath;
        report["click_zoom_jp"] = click("showJp") && uiValue("showJianpuLightbox").toBool();
        if (auto* window = findMainQQuickWindow()) {
            QKeyEvent escape(QEvent::KeyPress, Qt::Key_Escape, Qt::NoModifier);
            QCoreApplication::sendEvent(window, &escape);
            pump(120);
            report["jp_escape"] = !uiValue("showJianpuLightbox").toBool();
        }
    }

    openCompareScanFile(outDir + QStringLiteral("/verified_v050_quick_export.pdf"));
    for (int i = 0; i < 120 && m_omrComparePages.size() < 2 && m_sidecarError.isEmpty(); ++i) pump(100);
    // Let QtQuick polish the newly visible multi-page toolbar RowLayout before synthesizing clicks.
    pump(180);
    report[QStringLiteral("comparison_pages")] = m_omrComparePages.size();
    report["click_scan_pages"] = click("nextScan") && m_omrComparePageIndex == 1 && click("prevScan")
        && m_omrComparePageIndex == 0 && click("nextScan") && m_omrComparePageIndex == 1;
    report["click_zoom_scan"] = click("zmInMa") && uiValue("scanZoom").toDouble() > 1.1
        && click("zmOutMa") && uiValue("scanZoom").toDouble() < 1.01;
    report["click_rotate_scan"] = click("rotMa") && uiValue("scanRotation").toInt() == 90
        && click("zmRstMa") && uiValue("scanRotation").toInt() == 0;
    report[QStringLiteral("comparison_index")] = m_omrComparePageIndex;
    report[QStringLiteral("comparison_real")] = grabPng(QStringLiteral("verified_v050_compare_real.png"));
    report["click_hide_scan"] = click("hideScMa") && !m_showOmrCompare;

    // 3. Capture OMR Original-vs-Score Side-by-Side Split View (with multi-page controls!)
    setActiveMode(1); // 识谱
    QString sampleImg = qEnvironmentVariable("GRACEFUL_MELODY_SELFTEST_SCAN").trimmed();
    if (sampleImg.isEmpty() || !QFileInfo::exists(sampleImg)) {
        // Generate a clean synthetic 5-line test manuscript PNG so selftest has zero hardcoded user paths!
        sampleImg = outDir + QStringLiteral("/_qa_synthetic_scan.png");
        QImage syn(900, 1200, QImage::Format_RGB32);
        syn.fill(QColor(QStringLiteral("#FCF9F2")));
        QPainter painter(&syn);
        painter.setPen(QPen(QColor(QStringLiteral("#222222")), 2));
        for (int sys = 0; sys < 6; ++sys) {
            const int y0 = 140 + sys * 165;
            for (int ln = 0; ln < 5; ++ln) {
                painter.drawLine(70, y0 + ln * 14, 830, y0 + ln * 14);
            }
        }
        painter.end();
        syn.save(sampleImg);
    }
    if (QFileInfo::exists(sampleImg)) {
        handleDroppedFile(sampleImg);
        loadOmrCompareDemo(sampleImg);
    }
    pump(500);
    report[QStringLiteral("dropped_scan_routed_ok")] = (!m_omrInputFilePath.isEmpty() && m_activeMode == 1);
    report[QStringLiteral("shot_omr_split")] = grabPng(QStringLiteral("verified_v050_omr_split.png"));
    setShowOmrCompare(false);

    // 4. Capture Split/Merge drawer, Jianpu panel, Symbols drawer, Extension Center & About modal
    setActiveMode(2); // 拆合
    report[QStringLiteral("clear_message")] = m_sidecarMessage.isEmpty() && m_sidecarError.isEmpty();
    pump(350);
    report[QStringLiteral("shot_split_drawer")] = grabPng(QStringLiteral("verified_v050_split_drawer.png"));

    setActiveMode(3); // 简谱
    pump(350);
    report[QStringLiteral("shot_jianpu_panel")] = grabPng(QStringLiteral("verified_v050_jianpu_panel.png"));

    setActiveMode(4); // 符号 + 个人手写词典
    pump(350);
    report[QStringLiteral("shot_symbols_panel")] = grabPng(QStringLiteral("verified_v050_symbols_panel.png"));

    setActiveMode(0); // Back to 精修
    report[QStringLiteral("extension_click")] = click(QStringLiteral("openExtensions")) && m_showExtensionsModal;
    if (!m_showExtensionsModal) setShowExtensionsModal(true);
    pump(400);
    report[QStringLiteral("shot_extensions_modal")] = grabPng(QStringLiteral("verified_v050_extensions_modal.png"));
    if (auto* w = findMainQQuickWindow()) {
        QKeyEvent esc(QEvent::KeyPress, Qt::Key_Escape, Qt::NoModifier);
        QCoreApplication::sendEvent(w, &esc);
        pump(120);
        report[QStringLiteral("escape_extensions")] = !m_showExtensionsModal;
    }
    setShowExtensionsModal(false);

    setShowAboutModal(true);
    for (int i = 0; i < 30; ++i) {
        pump(150);
        if (!m_checkingUpdate && !m_updateInfo.isEmpty()) break;
    }
    pump(250);
    report[QStringLiteral("shot_about_modal")] = grabPng(QStringLiteral("verified_v050_about_modal.png"));
    setShowAboutModal(false);

    // 5. Toggle to optional Dark theme & capture, then restore Warm Ivory Light default!
    report[QStringLiteral("theme_click")] = click(QStringLiteral("theme")) && isDarkMode();
    if (!isDarkMode()) toggleTheme();
    pump(500);
    report[QStringLiteral("toggled_dark_mode")] = isDarkMode();
    report[QStringLiteral("shot_dark_alt")] = grabPng(QStringLiteral("verified_v050_dark_alt.png"));
    toggleTheme(); // Restore Warm Ivory Light default!
    pump(350);

    // 6. Check live GitHub Releases updater natively in C++
    checkForUpdates(QStringLiteral("stable"));
    for (int i = 0; i < 60 && m_checkingUpdate; ++i) {
        pump(150);
    }
    report[QStringLiteral("updater_latest")] = m_updateInfo.value(QStringLiteral("latestVersion")).toString();
    report[QStringLiteral("updater_error")] = m_updateInfo.value(QStringLiteral("error")).toString();
    report[QStringLiteral("updater_update_available")] = m_updateInfo.value(QStringLiteral("updateAvailable")).toBool();

    // 7. Anti-ad / anti-promo / anti-brand-leak gate: verify ZERO stray popup windows (e.g. MuseHub Holiday Sale!)
    QJsonArray strayWindows;
    QString mainWinTitle;
    QQuickWindow* primaryWin = findMainQQuickWindow();
    if (primaryWin) {
        mainWinTitle = primaryWin->title();
    }
    for (QWindow* w : QGuiApplication::topLevelWindows()) {
        if (!w || w == primaryWin || !w->isVisible()) continue;
        strayWindows.append(w->title().isEmpty() ? w->objectName() : w->title());
    }
    report[QStringLiteral("main_window_title")] = mainWinTitle;
    report[QStringLiteral("stray_popup_windows")] = strayWindows;

    // Write JSON report
    QFile rf(outDir + QStringLiteral("/selftest_report.json"));
    if (rf.open(QIODevice::WriteOnly | QIODevice::Truncate)) {
        rf.write(QJsonDocument(report).toJson(QJsonDocument::Indented));
        rf.close();
    }

    // Return cleanly without leaving dirty state or triggering save dialog
    QTimer::singleShot(300, qApp, &QCoreApplication::quit);
}
