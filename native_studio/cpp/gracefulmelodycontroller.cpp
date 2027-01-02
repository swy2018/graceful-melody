/*
 * SPDX-License-Identifier: GPL-3.0-only
 * 丝竹雅韵 (Graceful Melody) — Native C++20/Qt6 Orchestral Studio Controller
 */

#include "gracefulmelodycontroller_internal.h"
#include "internal/applicationactioncontroller.h"

using namespace mu::appshell;
using namespace mu::appshell::gm_internal;
using namespace mu::notation;
using namespace mu::engraving;
using namespace muse;
using namespace muse::actions;

namespace mu::appshell::gm_internal {

QList<InPlaceUndoSnapshot>& sharedInPlaceUndo()
{
    static QList<InPlaceUndoSnapshot> s;
    return s;
}

QList<InPlaceUndoSnapshot>& sharedInPlaceRedo()
{
    static QList<InPlaceUndoSnapshot> s;
    return s;
}

bool& sharedInPlaceReloading()
{
    static bool s = false;
    return s;
}

const void*& sharedRehearsalScanScore()
{
    static const void* s = nullptr;
    return s;
}

int& sharedRehearsalScanRev()
{
    static int s = -1;
    return s;
}

bool& sharedInNativeUndoRedo()
{
    static bool s = false;
    return s;
}

int& sharedLastNativeIdx()
{
    static int s = 0;
    return s;
}

quint64& sharedScanSessionToken()
{
    static quint64 s = 1;
    return s;
}

int& sharedScoreRevision()
{
    static int s = 0;
    return s;
}

SharedSidecarState& sharedSidecar()
{
    static SharedSidecarState s;
    return s;
}

QList<GracefulMelodyController*>& activeInstances()
{
    static QList<GracefulMelodyController*> list;
    return list;
}

QPointer<GracefulMelodyController>& sharedSidecarBusyOwner()
{
    static QPointer<GracefulMelodyController> owner;
    return owner;
}

SharedI18nCatalog& sharedI18nCatalog()
{
    static SharedI18nCatalog cat;
    return cat;
}

static void terminateTrackedProcess(QObject* receiver, QPointer<QProcess>& procRef, QString& tempPath)
{
    QProcess* proc = procRef.data();
    procRef.clear();
    const QString tmp = tempPath;
    tempPath.clear();
    if (proc) {
        proc->disconnect(receiver);
        if (proc->state() != QProcess::NotRunning) {
            proc->kill();
            proc->waitForFinished(1500);
        }
        proc->deleteLater();
    }
    if (!tmp.isEmpty()) {
        QFile::remove(tmp);
    }
}

} // namespace mu::appshell::gm_internal

GracefulMelodyController::GracefulMelodyController(QObject* parent)
    : QObject(parent)
    , muse::Contextable(muse::iocCtxForQmlObject(this))
    , m_nam(new QNetworkAccessManager(this))
{
    activeInstances().append(this);
}

GracefulMelodyController::~GracefulMelodyController()
{
    activeInstances().removeAll(this);
    abortActiveUpdateReplies();
    if (m_downloadFile) {
        m_downloadFile->close();
        delete m_downloadFile;
        m_downloadFile = nullptr;
    }
    if (m_extManifestReply) {
        m_extManifestReply->disconnect(this);
        m_extManifestReply->abort();
        m_extManifestReply->deleteLater();
        m_extManifestReply = nullptr;
    }
    if (m_extReply) {
        m_extReply->disconnect(this);
        m_extReply->abort();
        m_extReply->deleteLater();
        m_extReply = nullptr;
    }
    const bool ownedOrder = !m_activeOrderId.isEmpty();
    const bool ownedSidecarTask = (sharedSidecarBusyOwner() == this) || (m_batchExportProc != nullptr);
    if (sharedSidecarBusyOwner() == this) sharedSidecarBusyOwner().clear();
    const bool ownedBusyLock = m_billingCreatingOrder || m_omrLicenseBusy || ownedSidecarTask;
    const bool ownedRustCheck = (m_rustCheckProc != nullptr);
    const bool handoffOmrRefresh = m_omrProviderRefreshing
        || m_omrProviderStatus.value(QStringLiteral("mode")).toString() == QStringLiteral("checking")
        || m_omrProviderStatus.value(QStringLiteral("cached")).toBool();
    if (m_omrProviderReply) {
        m_omrProviderReply->disconnect(this);
        m_omrProviderReply->abort();
        m_omrProviderReply->deleteLater();
        m_omrProviderReply = nullptr;
    }
    if (m_omrLicenseReply) {
        m_omrLicenseReply->disconnect(this);
        m_omrLicenseReply->abort();
        m_omrLicenseReply->deleteLater();
        m_omrLicenseReply = nullptr;
    }
    if (m_billingChannelsReply) {
        m_billingChannelsReply->disconnect(this);
        m_billingChannelsReply->abort();
        m_billingChannelsReply->deleteLater();
        m_billingChannelsReply = nullptr;
    }
    if (m_billingOrderReply) {
        m_billingOrderReply->disconnect(this);
        m_billingOrderReply->abort();
        m_billingOrderReply->deleteLater();
        m_billingOrderReply = nullptr;
    }
    if (m_billingPollReply) {
        m_billingPollReply->disconnect(this);
        m_billingPollReply->abort();
        m_billingPollReply->deleteLater();
        m_billingPollReply = nullptr;
    }
    if (m_billingPollTimer) {
        m_billingPollTimer->stop();
        m_billingPollTimer->deleteLater();
        m_billingPollTimer = nullptr;
    }
    terminateTrackedProcess(this, m_rustRehProc, m_rustRehTempXml);
    terminateTrackedProcess(this, m_rustCheckProc, m_rustCheckTempXml);
    terminateTrackedProcess(this, m_batchExportProc, m_batchExportJobFile);
    // D3/D2-2: Only unblock peers when THIS destroyed instance owned the active order, busy lock, or Rust check
    if ((ownedOrder || ownedBusyLock || ownedRustCheck) && !activeInstances().isEmpty()) {
        QList<QPointer<GracefulMelodyController>> peers;
        for (auto* p : activeInstances()) peers.append(p);
        bool anyBusyLeft = false;
        for (auto peer : peers) {
            if (!peer || !peer->m_inited) continue;
            bool extChg = false;
            bool scChg = false;
            bool valChg = false;
            if (ownedOrder && !peer->m_activeBillingOrder.isEmpty() && peer->m_activeOrderId.isEmpty()) {
                peer->m_activeBillingOrder.clear();
                extChg = true;
            }
            if (ownedBusyLock && peer->m_sidecarBusy && !peer->m_billingCreatingOrder && !peer->m_omrLicenseBusy) {
                peer->m_sidecarBusy = false;
                if (ownedSidecarTask) peer->m_sidecarMessage.clear();
                scChg = true;
            }
            if (ownedRustCheck && peer->m_rustValidating && !peer->m_rustCheckProc) {
                peer->m_rustValidating = false;
                valChg = true;
            }
            if (peer->m_sidecarBusy || peer->m_showAboutModal || peer->m_showExtensionsModal || peer->m_showOnboardingModal) anyBusyLeft = true;
            if (extChg) emit peer->extensionsStateChanged();
            if (scChg) emit peer->sidecarStateChanged();
            if (valChg) emit peer->validationChanged();
        }
        if (qApp) qApp->setProperty("gmBlockFileDrop", anyBusyLeft);
    }
    if (m_extFile) {
        m_extFile->close();
        delete m_extFile;
        m_extFile = nullptr;
    }
    if (m_omrPollTimer) {
        m_omrPollTimer->stop();
        m_omrPollTimer->deleteLater();
        m_omrPollTimer = nullptr;
    }
    if (handoffOmrRefresh && !activeInstances().isEmpty() && !qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        for (auto* peer : activeInstances()) {
            if (peer && peer->m_inited && !peer->m_omrProviderRefreshing) {
                QPointer<GracefulMelodyController> targetPeer(peer);
                QTimer::singleShot(150, peer, [targetPeer]() {
                    if (targetPeer) targetPeer->refreshOmrProviderStatus();
                });
                break;
            }
        }
    }
    if (activeInstances().isEmpty()) {
        ApplicationActionController::setGlobalUndoRedoHandlers(nullptr, nullptr);
        stopSharedSidecar();
    }
}

namespace {
bool isTextInputFocusedInApp()
{
    for (QWindow* win : QGuiApplication::topLevelWindows()) {
        auto* qw = qobject_cast<QQuickWindow*>(win);
        if (!qw || !qw->isActive()) continue;
        if (QQuickItem* fi = qw->activeFocusItem()) {
            if (fi->inherits("QQuickTextInput") || fi->inherits("QQuickTextEdit")) {
                return true;
            }
        }
    }
    return false;
}

GracefulMelodyController* primaryActiveController(bool forRedo)
{
    const auto& stack = forRedo ? sharedInPlaceRedo() : sharedInPlaceUndo();
    if (!stack.isEmpty() && stack.last().scanOwner && stack.last().scanOwner->hasScore()) {
        return stack.last().scanOwner.data();
    }
    GracefulMelodyController* fallback = nullptr;
    for (auto* c : activeInstances()) {
        if (!c || !c->hasScore()) continue;
        if (!c->scanChecks().isEmpty()) return c;
        if (!fallback) fallback = c;
    }
    return fallback;
}

bool gmHandleGlobalUndo()
{
    if (isTextInputFocusedInApp()) return false;
    auto* c = primaryActiveController(false);
    if (!c) return false;
    if (c->sidecarBusy()) return true;
    if (c->preferControllerUndo()) {
        c->undo();
        return true;
    }
    return false;
}

bool gmHandleGlobalRedo()
{
    if (isTextInputFocusedInApp()) return false;
    auto* c = primaryActiveController(true);
    if (!c) return false;
    if (c->sidecarBusy()) return true;
    if (c->preferControllerRedo()) {
        c->redo();
        return true;
    }
    return false;
}
} // namespace

bool GracefulMelodyController::isDarkMode() const
{
    return uiConfiguration() ? uiConfiguration()->isDarkMode() : false;
}

QString GracefulMelodyController::langCode() const
{
    if (!languagesConfiguration()) {
        return QStringLiteral("zh_CN");
    }
    return normalizeSupportedLangCode(languagesConfiguration()->currentLanguageCode().val);
}

bool GracefulMelodyController::isZhLang() const
{
    const QString c = langCode();
    return c == QStringLiteral("zh_CN") || c == QStringLiteral("zh_TW");
}

bool GracefulMelodyController::isCjkLang() const
{
    const QString c = langCode();
    return c == QStringLiteral("zh_CN") || c == QStringLiteral("zh_TW")
           || c == QStringLiteral("ja") || c == QStringLiteral("ko");
}

QString GracefulMelodyController::langShortLabel() const
{
    const QString c = langCode();
    if (c == QStringLiteral("zh_CN")) return QStringLiteral("简中");
    if (c == QStringLiteral("zh_TW")) return QStringLiteral("繁中");
    if (c == QStringLiteral("ja")) return QStringLiteral("日本語");
    if (c == QStringLiteral("ko")) return QStringLiteral("한국어");
    if (c == QStringLiteral("fr")) return QStringLiteral("FR");
    if (c == QStringLiteral("de")) return QStringLiteral("DE");
    if (c == QStringLiteral("it")) return QStringLiteral("IT");
    if (c == QStringLiteral("es")) return QStringLiteral("ES");
    if (c == QStringLiteral("ru")) return QStringLiteral("RU");
    return QStringLiteral("EN");
}

QVariantList GracefulMelodyController::availableLanguages() const
{
    auto mk = [](const QString& code, const QString& nativeName, const QString& shortLbl) {
        QVariantMap m;
        m[QStringLiteral("code")] = code;
        m[QStringLiteral("nativeName")] = nativeName;
        m[QStringLiteral("shortLabel")] = shortLbl;
        return m;
    };
    return {
        mk(QStringLiteral("zh_CN"), QStringLiteral("简体中文"), QStringLiteral("简中")),
        mk(QStringLiteral("zh_TW"), QStringLiteral("繁體中文"), QStringLiteral("繁中")),
        mk(QStringLiteral("en"), QStringLiteral("English"), QStringLiteral("EN")),
        mk(QStringLiteral("ja"), QStringLiteral("日本語"), QStringLiteral("日本語")),
        mk(QStringLiteral("ko"), QStringLiteral("한국어"), QStringLiteral("한국어")),
        mk(QStringLiteral("fr"), QStringLiteral("Français"), QStringLiteral("FR")),
        mk(QStringLiteral("de"), QStringLiteral("Deutsch"), QStringLiteral("DE")),
        mk(QStringLiteral("it"), QStringLiteral("Italiano"), QStringLiteral("IT")),
        mk(QStringLiteral("es"), QStringLiteral("Español"), QStringLiteral("ES")),
        mk(QStringLiteral("ru"), QStringLiteral("Русский"), QStringLiteral("RU")),
    };
}

QString GracefulMelodyController::uiFontFamily() const
{
#ifdef Q_OS_MAC
    return QStringLiteral("PingFang SC");
#elif defined(Q_OS_WIN)
    return QStringLiteral("Microsoft YaHei UI");
#else
    return QStringLiteral("Noto Sans CJK SC");
#endif
}

QString GracefulMelodyController::trPair(const QString& activeLang, const QString& zhText, const QString& enText) const
{
    const QString lang = normalizeSupportedLangCode(activeLang);
    if (lang == QStringLiteral("zh_CN")) {
        return zhText;
    }
    if (lang == QStringLiteral("en")) {
        return enText;
    }
    auto& cat = sharedI18nCatalog();
    if (!cat.loaded) {
        cat.loaded = true;
        const QString p = findI18nCatalogPath();
        if (!p.isEmpty()) {
            QFile f(p);
            if (f.open(QIODevice::ReadOnly)) {
                const QJsonDocument doc = QJsonDocument::fromJson(f.readAll());
                const QJsonArray arr = doc.object().value(QStringLiteral("entries")).toArray();
                static const QStringList kExtraLangs = {
                    QStringLiteral("zh_TW"), QStringLiteral("ja"), QStringLiteral("ko"),
                    QStringLiteral("fr"), QStringLiteral("de"), QStringLiteral("it"),
                    QStringLiteral("es"), QStringLiteral("ru"),
                };
                for (const QJsonValue& rowVal : arr) {
                    const QJsonObject obj = rowVal.toObject();
                    const QString z = obj.value(QStringLiteral("zh_CN")).toString();
                    const QString e = obj.value(QStringLiteral("en")).toString();
                    const QString pairKey = z + QChar(0x1F) + e;
                    for (const QString& lc : kExtraLangs) {
                        const QString trVal = obj.value(lc).toString();
                        if (trVal.isEmpty()) continue;
                        auto& tbl = cat.tables[lc];
                        tbl.insert(pairKey, trVal);
                        if (!e.isEmpty() && !tbl.contains(e)) tbl.insert(e, trVal);
                        if (!z.isEmpty() && !tbl.contains(z)) tbl.insert(z, trVal);
                    }
                }
                cat.loadedPath = p;
            }
        }
    }
    const auto langIt = cat.tables.constFind(lang);
    if (langIt != cat.tables.constEnd()) {
        const auto& tbl = langIt.value();
        const QString pairKey = zhText + QChar(0x1F) + enText;
        auto it = tbl.constFind(pairKey);
        if (it != tbl.constEnd()) return it.value();
        it = tbl.constFind(enText);
        if (it != tbl.constEnd()) return it.value();
        it = tbl.constFind(zhText);
        if (it != tbl.constEnd()) return it.value();
    }
    return (lang == QStringLiteral("zh_TW")) ? zhText : enText;
}

QString GracefulMelodyController::trFmt(const QString& activeLang, const QString& zhText, const QString& enText,
                                        const QVariantList& args) const
{
    const QString tpl = trPair(activeLang, zhText, enText);
    if (args.isEmpty()) return tpl;
    QString out;
    out.reserve(tpl.size() + 32);
    for (int i = 0; i < tpl.size(); ++i) {
        if (tpl.at(i) == QLatin1Char('%') && (i + 1) < tpl.size()) {
            const int idx = tpl.at(i + 1).digitValue();
            if (idx >= 1 && idx <= args.size()) {
                out.append(args.at(idx - 1).toString());
                ++i;
                continue;
            }
        }
        out.append(tpl.at(i));
    }
    return out;
}

QString GracefulMelodyController::trText(const QString& zhText, const QString& enText) const
{
    return trPair(langCode(), zhText, enText);
}

void GracefulMelodyController::init()
{
    ApplicationActionController::setGlobalUndoRedoHandlers(&gmHandleGlobalUndo, &gmHandleGlobalRedo);
    if (m_inited) {
        refreshScoreState();
        refreshUndoState();
        return;
    }

    if (globalContext()) {
        if (auto state = globalContext()->playbackState()) {
            state->playbackStatusChanged().onReceive(this, [this](muse::audio::PlaybackStatus status) {
                emit playbackStateChanged();
                if (status != muse::audio::PlaybackStatus::Running && m_autosaveDeferred && m_scoreModified && m_hasScore) {
                    m_autosaveDeferred = false;
                    scheduleRecoveryAutosave();
                }
            }, Asyncable::Mode::SetReplace);
        }
        globalContext()->currentProjectChanged().onNotify(this, [this]() {
            trackRecentProject(!sharedInPlaceReloading());
        }, Asyncable::Mode::SetReplace);
        globalContext()->currentNotationChanged().onNotify(this, [this]() {
            emit playbackStateChanged();
            const bool inPlace = sharedInPlaceReloading();
            const auto curNotation = globalContext() ? globalContext()->currentNotation() : nullptr;
            const auto curProject = curNotation ? curNotation->project() : nullptr;
            const void* curProjPtr = static_cast<const void*>(curProject);
            const QString curProjPath = curProject ? curProject->path().toQString() : QString();
            const bool sameProject = (curProjPtr != nullptr
                && curProjPtr == m_attachedProjectPtr
                && curProjPath == m_attachedProjectPath);
            bool hideCompare = false;
            if (!inPlace) {
                sharedInPlaceUndo().clear();
                sharedInPlaceRedo().clear();
                if (!sameProject) {
                    m_omrMeasureConfidence.clear();
                    m_omrMeasureBboxes.clear();
                    m_activeScanHighlight.clear();
                    m_omrOverallConfidence = -1.0;
                    m_scanChecks.clear();
                    bumpScanSessionToken();
                    m_omrComparePages.clear();
                    m_omrPageStarts.clear();
                    m_omrOriginalMeasureCount = 0;
                    m_omrComparePageIndex = 0;
                    m_lastOmrSummary.clear();
                    m_lastOmrOutputPath.clear();
                    m_omrPreviewImagePath.clear();
                    if (m_showOmrCompare) {
                        m_showOmrCompare = false;
                        hideCompare = true;
                    }
                }
            }
            ++m_notationViewToken;
            invalidateScoreResults();
            if (hideCompare) {
                emit shellStateChanged();
            }
            if (!inPlace) {
                emit scoreReplaced();
            }
            attachToCurrentNotation();
            refreshScoreState();
            refreshUndoState();
            broadcastStateToAllInstances(this);
        }, Asyncable::Mode::SetReplace);
    }

    if (uiConfiguration()) {
        uiConfiguration()->currentThemeChanged().onNotify(this, [this]() {
            emit appearanceChanged();
        }, Asyncable::Mode::SetReplace);
    }

    if (languagesConfiguration()) {
        languagesConfiguration()->currentLanguageCode().ch.onReceive(this, [this](const QString&) {
            emit languageChanged();
        }, Asyncable::Mode::SetReplace);
    }

    loadRecentScores();
    bool firstView = true;
    for (auto* peer : activeInstances()) {
        if (peer != this && peer->m_inited) firstView = false;
    }
    trackRecentProject(firstView);
    attachToCurrentNotation();
    refreshScoreState();
    refreshUndoState();
    loadTheoryDictionary();
    loadCustomSymbols();
    ensureUserSoundFontDirRegistered();
    refreshExtensionPacks();
    hydrateCachedOmrProviderStatus();
    if (firstView) {
        if (!qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR") && m_externalOmrReady) {
            QTimer::singleShot(150, this, &GracefulMelodyController::refreshOmrProviderStatus);
        }
        checkPendingCrashRecovery();
        // Prune orphaned >24h temp files from crashed/aborted sessions without traversing symlinks or NTFS junctions
        const QString baseTempCanon = QFileInfo(QDir::tempPath()).canonicalFilePath();
        const QFileInfo liveDirInfo(QDir::tempPath() + QStringLiteral("/graceful_melody_live"));
        if (!baseTempCanon.isEmpty() && liveDirInfo.exists() && liveDirInfo.isDir()
            && !liveDirInfo.isSymLink() && !liveDirInfo.isJunction()) {
            const QString expectedCanon = baseTempCanon + QStringLiteral("/graceful_melody_live");
            const QString liveCanon = liveDirInfo.canonicalFilePath();
            if (!liveCanon.isEmpty() && liveCanon == expectedCanon) {
                const QDir liveTempDir(liveCanon);
                const QDateTime cutoff = QDateTime::currentDateTimeUtc().addSecs(-86400);
                const QStringList tempGlobs = {
                    QStringLiteral("live_*.musicxml"),
                    QStringLiteral("master_*.musicxml"),
                    QStringLiteral("inplace_*.musicxml"),
                    QStringLiteral("booklet_src_*.pdf"),
                };
                for (const QFileInfo& fi : liveTempDir.entryInfoList(tempGlobs, QDir::Files | QDir::NoSymLinks)) {
                    if (fi.isSymLink() || fi.isJunction()) continue;
                    const QString fCanon = fi.canonicalFilePath();
                    if (fCanon.isEmpty() || fi.canonicalPath() != liveCanon) continue;
                    const QDateTime mod = fi.lastModified().toUTC();
                    if (mod.isValid() && mod < cutoff) {
                        QFile::remove(fCanon);
                    }
                }
            }
        }
        m_autosaveDebounce = new QTimer(this);
        m_autosaveDebounce->setSingleShot(true);
        m_autosaveDebounce->setInterval(8000);
        connect(m_autosaveDebounce, &QTimer::timeout, this, [this]() {
            if (m_scoreModified && m_hasScore) {
                saveCrashRecoverySnapshotNow();
            }
        });
        m_autosaveTimer = new QTimer(this);
        m_autosaveTimer->setInterval(30000);
        connect(m_autosaveTimer, &QTimer::timeout, this, [this]() {
            if (m_scoreModified && m_hasScore) {
                saveCrashRecoverySnapshotNow();
            }
        });
        m_autosaveTimer->start();
        if (qApp) {
            connect(qApp, &QCoreApplication::aboutToQuit, this, [this]() {
                if (!m_hasCrashRecovery) {
                    clearCrashRecoverySnapshot();
                }
            });
        }
        if (!qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR") && !loadOnboardingDismissed()) {
            m_showOnboardingModal = true;
        }
    }
    m_inited = true;
    if (m_showOnboardingModal) {
        emit shellStateChanged();
        broadcastStateToAllInstances(this);
    }
    for (auto* peer : activeInstances()) {
        if (peer != this && peer->m_inited) {
            broadcastStateToAllInstances(peer);
            break;
        }
    }
    maybeScheduleSelfTest();
}

void GracefulMelodyController::clearPendingReports()
{
    m_pendingConsistencyAudit.clear();
    m_pendingReadinessReport.clear();
    m_pendingHygieneReport.clear();
    m_pendingBowingTemplateReport.clear();
    m_pendingBowingAuditReport.clear();
    m_pendingEnharmonicReport.clear();
    m_pendingPlayabilityReport.clear();
    m_pendingBackpropReport.clear();
    m_pendingDoublingMuteReport.clear();
    m_pendingErrataFixReport.clear();
    m_pendingMultirestReport.clear();
    m_pendingClearUncertainChecks = false;
    m_pendingClearSingleUncertainCheck.clear();
    m_pendingCopyReviewJobId.clear();
    m_pendingCopyReviewManifest.clear();
}

void GracefulMelodyController::invalidateScoreResults()
{
    ++m_scoreRevision;
    ++sharedScoreRevision();
    m_cachedDomScorePtr = nullptr;
    if (m_splitFromCurrent) {
        m_splitFromCurrent = false;
        m_splitPartItems.clear();
        m_splitPartsDir.clear();
        if (!m_sidecarBusy) {
            m_sidecarMessage = trText(QStringLiteral("总谱已更改，请重新拆分后再导出"), QStringLiteral("Score changed. Split again before exporting."));
        }
    }
    ++m_jianpuGeneration;
    m_validationPassed = false;
    m_validationErrors = m_validationWarnings = 0;
    m_rustValidating = false;
    m_validationIssues.clear();
    if (m_statusBanner == m_validationSummary) {
        m_statusBanner.clear();
        emit statusBannerChanged();
    }
    m_validationSummary.clear();
    m_jianpuPreviewPath.clear();
    m_lastJianpuPdfPath.clear();
    m_errataReport.clear();
    m_consistencyAudit.clear();
    m_instrumentationReport.clear();
    m_readinessReport.clear();
    m_hygieneReport.clear();
    m_bowingTemplateReport.clear();
    m_percussionReport.clear();
    m_conductorRoadmapReport.clear();
    m_bowingAuditReport.clear();
    m_enharmonicReport.clear();
    m_playabilityReport.clear();
    m_backpropReport.clear();
    m_doublingMuteReport.clear();
    m_errataFixReport.clear();
    m_clickTrackReport.clear();
    m_multirestReport.clear();
    m_excerptReport.clear();
    m_tourArchiveReport.clear();
    if (!sharedInPlaceReloading()) {
        clearPendingReports();
    }
    m_rehearsalLayerCount = -1;
    emit scoreStateChanged();
    emit validationChanged();
    emit sidecarStateChanged();
}

void GracefulMelodyController::attachToCurrentNotation()
{
    m_cachedDomScorePtr = nullptr;
    INotationPtr notation = globalContext() ? globalContext()->currentNotation() : nullptr;
    if (!notation) {
        m_attachedProjectPtr = nullptr;
        m_attachedProjectPath.clear();
        return;
    }
    const auto proj = notation->project();
    const void* projPtr = static_cast<const void*>(proj);
    const QString projPath = proj ? proj->path().toQString() : QString();
    const bool sameProject = (projPtr != nullptr
        && projPtr == m_attachedProjectPtr
        && projPath == m_attachedProjectPath);
    m_attachedProjectPtr = projPtr;
    m_attachedProjectPath = projPath;

    // Opening an imported or reviewed score may create a second process. Pair only this
    // export with pages & remaining checks from the originating local job, in selected-page order (R2-04).
    // Skip re-reading review.json when merely switching part tabs within the SAME project (R3-02)!
    if (!sharedInPlaceReloading() && !sameProject && proj) {
        const QFileInfo scoreFile(notation->project()->path().toQString());
        QString reviewJobId;
        const auto omrMatch = QRegularExpression(QStringLiteral("^omr_(omr_[a-f0-9]{8})_")).match(scoreFile.fileName());
        const auto revMatch = QRegularExpression(QStringLiteral("^(reviewed_score_[A-Za-z0-9_-]+)\\.musicxml$")).match(scoreFile.fileName());
        if (omrMatch.hasMatch()) {
            reviewJobId = omrMatch.captured(1);
        } else if (revMatch.hasMatch()) {
            reviewJobId = revMatch.captured(1);
        }
        if (!reviewJobId.isEmpty() && scoreFile.absoluteDir() == QDir(userExportsDir())) {
            const QString runsRootCanon = QFileInfo(userDataRoot() + QStringLiteral("/workspace_runs")).canonicalFilePath();
            const QDir job(userDataRoot() + QStringLiteral("/workspace_runs/") + reviewJobId);
            QFile context(job.filePath(QStringLiteral("review.json")));
            if (context.open(QIODevice::ReadOnly)) {
                const auto review = QJsonDocument::fromJson(context.readAll()).object();
                if (scoreFile.fileName() == review.value(QStringLiteral("score")).toString()) {
                    QVariantList pages;
                    bool pageError = false;
                    for (const auto& v : review.value(QStringLiteral("pages")).toArray()) {
                        const auto entry = v.toString().trimmed();
                        if (entry.isEmpty()) { pageError = true; break; }
                        QFileInfo page;
                        if (entry.startsWith(QStringLiteral("file://"), Qt::CaseInsensitive)) {
                            page = QFileInfo(QUrl(entry).toLocalFile());
                        } else if (QFileInfo(entry).isAbsolute()) {
                            page = QFileInfo(entry);
                        } else {
                            page = QFileInfo(job.filePath(entry));
                            if (page.fileName() != entry) { pageError = true; break; }
                        }
                        const QString canonPage = page.canonicalFilePath();
                        if (!page.isFile() || page.isSymLink() || page.suffix().toLower() != QStringLiteral("png")
                            || runsRootCanon.isEmpty() || !canonPage.startsWith(runsRootCanon + QStringLiteral("/"))) {
                            pageError = true;
                            break;
                        }
                        pages << QUrl::fromLocalFile(canonPage).toString();
                    }
                    if (pageError) pages.clear();
                    m_lastOmrSummary = review.value(QStringLiteral("summary")).toString();
                    m_lastOmrOutputPath = scoreFile.absoluteFilePath();
                    m_sidecarMessage = m_lastOmrSummary;
                    m_omrComparePages = pages;
                    m_scanChecks = review.value(QStringLiteral("checks")).toArray().toVariantList();
                    bumpScanSessionToken();
                    m_omrMeasureConfidence = review.value(QStringLiteral("measureConfidence")).toArray().toVariantList();
                    m_omrMeasureBboxes = review.value(QStringLiteral("measureBboxes")).toArray().toVariantList();
                    if (m_omrMeasureBboxes.isEmpty()) {
                        for (const auto& mv : m_omrMeasureConfidence) {
                            const auto mm = mv.toMap();
                            if (mm.value(QStringLiteral("bbox")).toList().size() == 4) {
                                m_omrMeasureBboxes.append(mm);
                            }
                        }
                    }
                    m_omrOverallConfidence = review.value(QStringLiteral("overallConfidence")).isDouble()
                        ? review.value(QStringLiteral("overallConfidence")).toDouble(-1.0)
                        : -1.0;
                    m_omrPageStarts = review.value(QStringLiteral("pageStarts")).toArray().toVariantList();
                    m_omrOriginalMeasureCount = review.value(QStringLiteral("bars")).toInt();
                    m_omrComparePageIndex = 0;
                    m_showOmrCompare = !pages.isEmpty();
                    m_omrPreviewImagePath = pages.value(0).toString();
                    updateActiveScanHighlight(false);
                    if (pages.isEmpty() && !review.value(QStringLiteral("pages")).toArray().isEmpty()) {
                        m_sidecarError = trText(QStringLiteral("未找到配套原稿"), QStringLiteral("Original scan unavailable"));
                    }
                    emit sidecarStateChanged();
                    emit shellStateChanged();
                }
            }
        }
    }
    // Defer Rust rehearsal-layer scan to next event-loop tick so we never export MusicXML synchronously inside setCurrentProject()
    QTimer::singleShot(0, this, &GracefulMelodyController::runRustRehearsalCountAsync);
    notation->notationChanged().onNotify(this, [this]() {
        refreshScoreState();
        refreshUndoState();
    }, Asyncable::Mode::SetReplace);

    if (notation->undoStack()) {
        if (!sameProject) {
            sharedLastNativeIdx() = static_cast<int>(notation->undoStack()->currentStateIndex());
        }
        // B12-R5-02 & B12-R6-02: Native undoRedoNotification() fires strictly BEFORE stackChanged() on every native undo/redo/history step.
        // Track per-instance m_pendingNativeUndoRedo so multiple QML controller instances never clear each other's flag,
        // and prune any stale session-only undo snapshots attached to an erased native redo branch (> prevIdx) on new edits!
        notation->undoStack()->undoRedoNotification().onNotify(this, [this]() {
            m_pendingNativeUndoRedo = true;
        }, Asyncable::Mode::SetReplace);
        notation->undoStack()->stackChanged().onNotify(this, [this]() {
            auto cur = globalContext() ? globalContext()->currentNotation() : nullptr;
            const bool wasNativeStep = m_pendingNativeUndoRedo || sharedInNativeUndoRedo();
            m_pendingNativeUndoRedo = false;
            const int curIdx = (cur && cur->undoStack()) ? static_cast<int>(cur->undoStack()->currentStateIndex()) : -1;
            const int prevIdx = sharedLastNativeIdx();
            if (!sharedInPlaceReloading() && !wasNativeStep && curIdx >= 0 && curIdx != prevIdx
                && cur && cur->undoStack() && cur->undoStack()->canUndo() && !cur->undoStack()->canRedo()) {
                sharedInPlaceRedo().clear();
                auto& uStack = sharedInPlaceUndo();
                for (int i = uStack.size() - 1; i >= 0; --i) {
                    if (!uStack[i].compressedXml.isEmpty()) {
                        break; // B12-R7-02: Never cross an in-place XML reload boundary into a prior native stack generation!
                    }
                    if (uStack[i].hasScanChecks && uStack[i].nativeStateIdx > prevIdx) {
                        uStack.removeAt(i);
                    }
                }
            }
            if (curIdx >= 0) {
                sharedLastNativeIdx() = curIdx;
            }
            invalidateScoreResults();
            refreshUndoState();
            refreshScoreState();
            scheduleRecoveryAutosave();
        }, Asyncable::Mode::SetReplace);
    }

    if (notation->interaction()) {
        if (auto input = notation->interaction()->noteInput()) {
            input->stateChanged().onNotify(this, [this]() {
                auto current = globalContext()->currentNotation();
                auto input = current && current->interaction() ? current->interaction()->noteInput() : nullptr;
                const bool active = input && input->isNoteInputMode();
                if (active != m_isNoteInput) {
                    m_isNoteInput = active;
                    emit playbackStateChanged();
                }
                if (!active && m_autosaveDeferred && m_scoreModified && m_hasScore) {
                    m_autosaveDeferred = false;
                    scheduleRecoveryAutosave();
                }
            }, Asyncable::Mode::SetReplace);
        }
        notation->interaction()->selectionChanged().onNotify(this, [this]() {
            refreshScoreState(false);
        }, Asyncable::Mode::SetReplace);
    }

    if (notation->style()) {
        notation->style()->styleChanged().onNotify(this, [this]() {
            refreshScoreState();
        }, Asyncable::Mode::SetReplace);
    }
}

void GracefulMelodyController::bumpScanSessionToken()
{
    const quint64 tok = ++sharedScanSessionToken();
    bool pruned = false;
    auto pruneSessionOnly = [tok, &pruned](QList<InPlaceUndoSnapshot>& st) {
        for (int i = st.size() - 1; i >= 0; --i) {
            if (st[i].compressedXml.isEmpty() && st[i].scanSessionToken != tok) {
                st.removeAt(i);
                pruned = true;
            }
        }
    };
    pruneSessionOnly(sharedInPlaceUndo());
    pruneSessionOnly(sharedInPlaceRedo());
    if (pruned) {
        for (auto* peer : activeInstances()) {
            if (peer && peer->m_inited) peer->refreshUndoState();
        }
    }
}

void GracefulMelodyController::refreshUndoState()
{
    INotationPtr notation = globalContext() ? globalContext()->currentNotation() : nullptr;
    bool nativeU = false;
    bool nativeR = false;
    QString uName;
    QString rName;

    if (notation && notation->undoStack()) {
        auto stack = notation->undoStack();
        nativeU = stack->canUndo();
        nativeR = stack->canRedo();
        if (nativeU) {
            uName = stack->topMostUndoActionName().qTranslated();
        }
        if (nativeR) {
            rName = stack->topMostRedoActionName().qTranslated();
        }
    }

    const int curNativeIdx = (notation && notation->undoStack())
        ? static_cast<int>(notation->undoStack()->currentStateIndex())
        : -1;
    const bool topSessionUndoMatches = !sharedInPlaceUndo().isEmpty()
        && sharedInPlaceUndo().last().compressedXml.isEmpty()
        && sharedInPlaceUndo().last().hasScanChecks
        && sharedInPlaceUndo().last().nativeStateIdx == curNativeIdx;
    const bool topSessionRedoMatches = !sharedInPlaceRedo().isEmpty()
        && sharedInPlaceRedo().last().compressedXml.isEmpty()
        && sharedInPlaceRedo().last().hasScanChecks
        && sharedInPlaceRedo().last().nativeStateIdx == curNativeIdx;

    const bool canU = nativeU || !sharedInPlaceUndo().isEmpty();
    const bool canR = nativeR || !sharedInPlaceRedo().isEmpty();
    const bool prefU = (topSessionUndoMatches || !nativeU) && !sharedInPlaceUndo().isEmpty();
    const bool prefR = (topSessionRedoMatches || !nativeR) && !sharedInPlaceRedo().isEmpty();
    if (prefU) {
        uName = sharedInPlaceUndo().last().label;
    }
    if (prefR) {
        rName = sharedInPlaceRedo().last().label;
    }

    if (m_canUndo != canU || m_canRedo != canR || m_nativeCanUndo != nativeU || m_nativeCanRedo != nativeR
        || m_preferControllerUndo != prefU || m_preferControllerRedo != prefR
        || m_undoActionName != uName || m_redoActionName != rName) {
        m_canUndo = canU;
        m_canRedo = canR;
        m_nativeCanUndo = nativeU;
        m_nativeCanRedo = nativeR;
        m_preferControllerUndo = prefU;
        m_preferControllerRedo = prefR;
        m_undoActionName = uName;
        m_redoActionName = rName;
        emit undoStateChanged();
    }
}

void GracefulMelodyController::refreshScoreState(bool fullDomScan)
{
    INotationPtr notation = globalContext() ? globalContext()->currentNotation() : nullptr;
    if (!notation || !notation->elements() || !notation->elements()->msScore()) {
        m_hasScore = false;
        m_scoreTitle.clear();
        m_measureCount = 0;
        m_barNumbers.clear();
        m_cachedDomScorePtr = nullptr;
        m_cachedDomMeasureCount = 0;
        m_cachedDomPartCount = 0;
        m_cachedDomStaffCount = 0;
        m_cachedDomRevision = -1;
        m_cachedDomNotationToken = -1;
        m_cachedDomUndoIdx = -2;
        m_autosaveDeferred = false;
        m_currentMeasure = 1;
        m_currentMeasurePos = 1;
        m_currentStaffIndex = 0;
        m_selectedStartBar = 0;
        m_selectedEndBar = 0;
        m_scoreModified = false;
        m_isConcertPitch = false;
        m_activeScanHighlight.clear();
        if (m_isNoteInput) {
            m_isNoteInput = false;
            emit playbackStateChanged();
        }
        m_partsList.clear();
        m_rehearsalMarks.clear();
        emit scoreStateChanged();
        return;
    }

    Score* score = notation->elements()->msScore();
    const int curUndoIdx = notation->undoStack()
        ? static_cast<int>(notation->undoStack()->currentStateIndex())
        : -1;
    const bool reuseDomCache = !fullDomScan
        && m_cachedDomScorePtr == static_cast<const void*>(score)
        && m_cachedDomRevision == m_scoreRevision
        && m_cachedDomNotationToken == m_notationViewToken
        && m_cachedDomUndoIdx == curUndoIdx
        && m_cachedDomPartCount == score->parts().size()
        && m_cachedDomStaffCount == score->nstaves()
        && !m_barNumbers.isEmpty()
        && m_cachedDomMeasureCount == static_cast<int>(score->nmeasures());

    m_hasScore = true;
    m_scoreTitle = notation->workTitle().trimmed();
    if (m_scoreTitle.isEmpty()) {
        m_scoreTitle = notation->projectNameAndPartName();
    }
    if (!reuseDomCache) {
        m_barNumbers.clear();
        for (auto* bar = score->firstMeasure(); bar; bar = bar->nextMeasure()) {
            // Strict anacrusis check: only an irregular opening bar genuinely shorter than time signature is a pickup (0)
            const bool pickup = m_barNumbers.isEmpty() && bar->irregular()
                                && bar->ticks() < bar->timesig()
                                && bar->nextMeasure()
                                && bar->nextMeasure()->no() == bar->no();
            m_barNumbers.append(pickup ? 0 : bar->no() + 1);
        }
        m_measureCount = int(m_barNumbers.size());
    }
    const bool wasModified = m_scoreModified;
    m_scoreModified = (notation->project() && notation->project()->needSave().val);
    m_isConcertPitch = notation->style() && notation->style()->styleValue(mu::notation::StyleId::concertPitch).toBool();
    if (wasModified && !m_scoreModified) {
        m_autosaveDeferred = false;
        if (!m_hasCrashRecovery) {
            clearCrashRecoverySnapshot();
        }
    }
    const bool active = notation->interaction() && notation->interaction()->noteInput() && notation->interaction()->noteInput()->isNoteInputMode();
    if (active != m_isNoteInput) {
        m_isNoteInput = active;
        emit playbackStateChanged();
        if (!active && m_autosaveDeferred && m_scoreModified && m_hasScore) {
            m_autosaveDeferred = false;
            scheduleRecoveryAutosave();
        }
    }

    // Current selected measure + Canvas Selection Range (Photoshop/Dorico zero-typing range edits!)
    m_currentMeasure = m_barNumbers.value(0, 1);
    m_currentMeasurePos = 1;
    m_currentStaffIndex = 0;
    m_selectedStartBar = 0;
    m_selectedEndBar = 0;
    bool hasMeasureSelection = false;
    if (notation->interaction()) {
        auto sel = notation->interaction()->selection();
        const bool hasActualSelection = (sel && !sel->isNone());
        if (auto* selM = notation->interaction()->selectedMeasure()) {
            const int mIdx = selM->measureIndex();
            m_currentMeasurePos = std::max(1, mIdx + 1);
            m_currentMeasure = m_barNumbers.value(mIdx, m_currentMeasure);
            if (hasActualSelection) {
                hasMeasureSelection = true;
            }
        }
        if (sel && sel->isRange() && sel->range()) {
            m_currentStaffIndex = std::max(0, static_cast<int>(sel->range()->startStaffIndex()));
            const auto mr = sel->range()->measureRange();
            if (mr.startMeasure && mr.endMeasure) {
                const int startIdx = mr.startMeasure->measureIndex();
                m_selectedStartBar = startIdx + 1;
                const auto* last = mr.endMeasure->isMMRest() ? mr.endMeasure->mmRestLast() : mr.endMeasure;
                m_selectedEndBar = last ? last->measureIndex() + 1 : 0;
                if (m_selectedStartBar > m_selectedEndBar) {
                    std::swap(m_selectedStartBar, m_selectedEndBar);
                }
                if (!notation->interaction()->selectedMeasure() && startIdx >= 0) {
                    m_currentMeasurePos = std::max(1, startIdx + 1);
                    m_currentMeasure = m_barNumbers.value(startIdx, m_currentMeasure);
                    if (hasActualSelection) {
                        hasMeasureSelection = true;
                    }
                }
            }
        } else if (sel && sel->element()) {
            m_currentStaffIndex = std::max(0, static_cast<int>(sel->element()->staffIdx()));
        }
    }

    if (!reuseDomCache) {
        // Parts list
        QVariantList parts;
        const auto& scoreParts = score->parts();
        for (size_t i = 0; i < scoreParts.size(); ++i) {
            Part* p = scoreParts[i];
            if (!p) continue;
            QString name = p->longName().toQString().trimmed();
            if (name.isEmpty()) {
                name = p->partName().toQString().trimmed();
            }
            if (name.isEmpty()) {
                name = QStringLiteral("Part %1").arg(i + 1);
            }
            int staffIdx = 0;
            const int staffCnt = static_cast<int>(p->staves().size());
            if (!p->staves().empty() && p->staves().front()) {
                staffIdx = static_cast<int>(p->staves().front()->idx());
            }
            QVariantMap item;
            item[QStringLiteral("index")] = static_cast<int>(i);
            item[QStringLiteral("partId")] = QStringLiteral("P%1").arg(i + 1);
            item[QStringLiteral("staffIndex")] = staffIdx;
            item[QStringLiteral("staffCount")] = std::max(1, staffCnt);
            item[QStringLiteral("name")] = name;
            parts.append(item);
        }
        m_partsList = parts;

        // Rehearsal marks scan (only on actual score/structure changes, skipped on pure selection clicks)
        QVariantList marks;
        int position = 0;
        for (Measure* m = score->firstMeasure(); m; m = m->nextMeasure()) {
            ++position;
            for (Segment* seg = m->first(); seg; seg = seg->next()) {
                for (EngravingItem* ann : seg->annotations()) {
                    if (ann && ann->isRehearsalMark()) {
                        auto* rm = static_cast<RehearsalMark*>(ann);
                        QString txt = rm->plainText().toQString().trimmed();
                        if (!txt.isEmpty()) {
                            QVariantMap rmItem;
                            rmItem[QStringLiteral("label")] = txt;
                            rmItem[QStringLiteral("measure")] = m_barNumbers.at(position - 1);
                            rmItem[QStringLiteral("position")] = position;
                            marks.append(rmItem);
                        }
                    }
                }
            }
        }
        m_rehearsalMarks = marks;
        m_cachedDomScorePtr = static_cast<const void*>(score);
        m_cachedDomMeasureCount = int(m_barNumbers.size());
        m_cachedDomPartCount = score->parts().size();
        m_cachedDomStaffCount = score->nstaves();
        m_cachedDomRevision = m_scoreRevision;
        m_cachedDomNotationToken = m_notationViewToken;
        m_cachedDomUndoIdx = curUndoIdx;
    }
    updateActiveScanHighlight(hasMeasureSelection);
    emit scoreStateChanged();
    refreshUndoState();
}

void GracefulMelodyController::broadcastStateToAllInstances(const GracefulMelodyController* source)
{
    if (!source || !source->m_inited) return;
    if (source->m_sidecarBusy) {
        if (!sharedSidecarBusyOwner()) {
            sharedSidecarBusyOwner() = const_cast<GracefulMelodyController*>(source);
        }
    } else if (sharedSidecarBusyOwner() == source) {
        sharedSidecarBusyOwner().clear();
    }
    if (qApp) qApp->setProperty("gmBlockFileDrop", source->m_sidecarBusy || source->m_showAboutModal || source->m_showExtensionsModal || source->m_showOnboardingModal);
    QList<QPointer<GracefulMelodyController>> peers;
    for (auto* item : activeInstances()) peers.append(item);
    for (auto inst : peers) {
        if (!inst || inst == source || !inst->m_inited) continue;
        inst->m_statusBanner = source->m_statusBanner;
        inst->m_lastEditLatencyMs = source->m_lastEditLatencyMs;
        emit inst->statusBannerChanged();
        inst->m_rustValidating = source->m_rustValidating;
        inst->m_validationPassed = source->m_validationPassed;
        inst->m_validationErrors = source->m_validationErrors;
        inst->m_validationWarnings = source->m_validationWarnings;
        inst->m_rustElapsedMs = source->m_rustElapsedMs;
        inst->m_validationSummary = source->m_validationSummary;
        inst->m_validationIssues = source->m_validationIssues;
        emit inst->validationChanged();
        if (inst->m_activeMode != source->m_activeMode
            || inst->m_showClassicMenu != source->m_showClassicMenu
            || inst->m_showAboutModal != source->m_showAboutModal
            || inst->m_showExtensionsModal != source->m_showExtensionsModal
            || inst->m_showOmrCompare != source->m_showOmrCompare
            || inst->m_showHistoryTab != source->m_showHistoryTab
            || inst->m_studioPanelVisible != source->m_studioPanelVisible
            || inst->m_preferSaveAsCopy != source->m_preferSaveAsCopy
            || inst->m_showOnboardingModal != source->m_showOnboardingModal) {
            inst->m_activeMode = source->m_activeMode;
            inst->m_showClassicMenu = source->m_showClassicMenu;
            inst->m_showAboutModal = source->m_showAboutModal;
            inst->m_showExtensionsModal = source->m_showExtensionsModal;
            inst->m_showOmrCompare = source->m_showOmrCompare;
            inst->m_showHistoryTab = source->m_showHistoryTab;
            inst->m_studioPanelVisible = source->m_studioPanelVisible;
            inst->m_preferSaveAsCopy = source->m_preferSaveAsCopy;
            inst->m_showOnboardingModal = source->m_showOnboardingModal;
            emit inst->shellStateChanged();
        }
        if (inst->m_activeScanHighlight != source->m_activeScanHighlight
            || inst->m_notationViewToken != source->m_notationViewToken) {
            inst->m_activeScanHighlight = source->m_activeScanHighlight;
            inst->m_notationViewToken = source->m_notationViewToken;
            emit inst->scoreStateChanged();
        }
        if (inst->m_lastOmrOutputPath != source->m_lastOmrOutputPath
            || inst->m_lastOmrSummary != source->m_lastOmrSummary
            || inst->m_lastMergeOutputPath != source->m_lastMergeOutputPath
            || inst->m_sidecarBusy != source->m_sidecarBusy
            || inst->m_sidecarMessage != source->m_sidecarMessage
            || inst->m_sidecarError != source->m_sidecarError
            || inst->m_omrActiveJobId != source->m_omrActiveJobId
            || inst->m_omrPreviewImagePath != source->m_omrPreviewImagePath
            || inst->m_omrInputFilePath != source->m_omrInputFilePath
            || inst->m_cueAllowClef != source->m_cueAllowClef
            || inst->m_cueIncludePercussion != source->m_cueIncludePercussion
            || inst->m_compareBatch != source->m_compareBatch
            || inst->m_scanChecks != source->m_scanChecks
            || inst->m_omrMeasureConfidence != source->m_omrMeasureConfidence
            || inst->m_omrMeasureBboxes != source->m_omrMeasureBboxes
            || inst->m_omrOverallConfidence != source->m_omrOverallConfidence
            || inst->m_errataReport != source->m_errataReport
            || inst->m_consistencyAudit != source->m_consistencyAudit
            || inst->m_instrumentationReport != source->m_instrumentationReport
            || inst->m_readinessReport != source->m_readinessReport
            || inst->m_hygieneReport != source->m_hygieneReport
            || inst->m_bowingTemplateReport != source->m_bowingTemplateReport
            || inst->m_percussionReport != source->m_percussionReport
            || inst->m_conductorRoadmapReport != source->m_conductorRoadmapReport
            || inst->m_bowingAuditReport != source->m_bowingAuditReport
            || inst->m_enharmonicReport != source->m_enharmonicReport
            || inst->m_playabilityReport != source->m_playabilityReport
            || inst->m_backpropReport != source->m_backpropReport
            || inst->m_concertProgramReport != source->m_concertProgramReport
            || inst->m_doublingMuteReport != source->m_doublingMuteReport
            || inst->m_errataFixReport != source->m_errataFixReport
            || inst->m_clickTrackReport != source->m_clickTrackReport
            || inst->m_multirestReport != source->m_multirestReport
            || inst->m_excerptReport != source->m_excerptReport
            || inst->m_tourArchiveReport != source->m_tourArchiveReport
            || inst->m_partbookReport != source->m_partbookReport
            || inst->m_partbookAlignPlan != source->m_partbookAlignPlan
            || inst->m_batchQueueResult != source->m_batchQueueResult
            || inst->m_rehearsalLayerCount != source->m_rehearsalLayerCount
            || inst->m_omrPageStarts != source->m_omrPageStarts
            || inst->m_omrOriginalMeasureCount != source->m_omrOriginalMeasureCount
            || inst->m_omrComparePages != source->m_omrComparePages
            || inst->m_omrComparePageIndex != source->m_omrComparePageIndex
            || inst->m_omrProgress != source->m_omrProgress
            || inst->m_splitFromCurrent != source->m_splitFromCurrent
            || inst->m_splitPartItems != source->m_splitPartItems
            || inst->m_splitPartsDir != source->m_splitPartsDir
            || inst->m_jianpuPreviewPath != source->m_jianpuPreviewPath
            || inst->m_jianpuText != source->m_jianpuText
            || inst->m_lastJianpuPdfPath != source->m_lastJianpuPdfPath) {
            inst->m_lastOmrOutputPath = source->m_lastOmrOutputPath;
            inst->m_lastOmrSummary = source->m_lastOmrSummary;
            inst->m_lastMergeOutputPath = source->m_lastMergeOutputPath;
            inst->m_sidecarBusy = source->m_sidecarBusy;
            inst->m_sidecarMessage = source->m_sidecarMessage;
            inst->m_sidecarError = source->m_sidecarError;
            inst->m_omrActiveJobId = source->m_omrActiveJobId;
            inst->m_omrPreviewImagePath = source->m_omrPreviewImagePath;
            inst->m_omrInputFilePath = source->m_omrInputFilePath;
            inst->m_cueAllowClef = source->m_cueAllowClef;
            inst->m_cueIncludePercussion = source->m_cueIncludePercussion;
            inst->m_compareBatch = source->m_compareBatch;
            inst->m_omrComparePages = source->m_omrComparePages;
            inst->m_scanChecks = source->m_scanChecks;
            inst->m_omrMeasureConfidence = source->m_omrMeasureConfidence;
            inst->m_omrMeasureBboxes = source->m_omrMeasureBboxes;
            inst->m_omrOverallConfidence = source->m_omrOverallConfidence;
            inst->m_errataReport = source->m_errataReport;
            inst->m_consistencyAudit = source->m_consistencyAudit;
            inst->m_instrumentationReport = source->m_instrumentationReport;
            inst->m_readinessReport = source->m_readinessReport;
            inst->m_hygieneReport = source->m_hygieneReport;
            inst->m_bowingTemplateReport = source->m_bowingTemplateReport;
            inst->m_percussionReport = source->m_percussionReport;
            inst->m_conductorRoadmapReport = source->m_conductorRoadmapReport;
            inst->m_bowingAuditReport = source->m_bowingAuditReport;
            inst->m_enharmonicReport = source->m_enharmonicReport;
            inst->m_playabilityReport = source->m_playabilityReport;
            inst->m_backpropReport = source->m_backpropReport;
            inst->m_concertProgramReport = source->m_concertProgramReport;
            inst->m_doublingMuteReport = source->m_doublingMuteReport;
            inst->m_errataFixReport = source->m_errataFixReport;
            inst->m_clickTrackReport = source->m_clickTrackReport;
            inst->m_multirestReport = source->m_multirestReport;
            inst->m_excerptReport = source->m_excerptReport;
            inst->m_tourArchiveReport = source->m_tourArchiveReport;
            inst->m_partbookReport = source->m_partbookReport;
            inst->m_partbookAlignPlan = source->m_partbookAlignPlan;
            inst->m_batchQueueResult = source->m_batchQueueResult;
            inst->m_rehearsalLayerCount = source->m_rehearsalLayerCount;
            inst->m_omrPageStarts = source->m_omrPageStarts;
            inst->m_omrOriginalMeasureCount = source->m_omrOriginalMeasureCount;
            inst->m_omrComparePageIndex = source->m_omrComparePageIndex;
            inst->m_omrProgress = source->m_omrProgress;
            inst->m_attachedProjectPtr = source->m_attachedProjectPtr;
            inst->m_attachedProjectPath = source->m_attachedProjectPath;
            inst->m_splitFromCurrent = source->m_splitFromCurrent;
            inst->m_splitPartItems = source->m_splitPartItems;
            inst->m_splitPartsDir = source->m_splitPartsDir;
            inst->m_jianpuPreviewPath = source->m_jianpuPreviewPath;
            inst->m_jianpuText = source->m_jianpuText;
            inst->m_lastJianpuPdfPath = source->m_lastJianpuPdfPath;
            emit inst->sidecarStateChanged();
        }
        if (inst->m_checkingUpdate != source->m_checkingUpdate
            || inst->m_downloadingUpdate != source->m_downloadingUpdate
            || inst->m_updateInfo != source->m_updateInfo
            || inst->m_downloadProgress != source->m_downloadProgress) {
            inst->m_checkingUpdate = source->m_checkingUpdate;
            inst->m_downloadingUpdate = source->m_downloadingUpdate;
            inst->m_updateInfo = source->m_updateInfo;
            inst->m_downloadProgress = source->m_downloadProgress;
            emit inst->updateStateChanged();
        }
        if (inst->m_lastDiagnosticsNotice != source->m_lastDiagnosticsNotice) {
            inst->m_lastDiagnosticsNotice = source->m_lastDiagnosticsNotice;
            emit inst->diagnosticsNoticeChanged();
        }
        if (inst->m_hasCrashRecovery != source->m_hasCrashRecovery
            || inst->m_crashRecoveryTitle != source->m_crashRecoveryTitle
            || inst->m_crashRecoveryTime != source->m_crashRecoveryTime
            || inst->m_crashRecoveryFile != source->m_crashRecoveryFile) {
            inst->m_hasCrashRecovery = source->m_hasCrashRecovery;
            inst->m_crashRecoveryTitle = source->m_crashRecoveryTitle;
            inst->m_crashRecoveryTime = source->m_crashRecoveryTime;
            inst->m_crashRecoveryFile = source->m_crashRecoveryFile;
            emit inst->crashRecoveryChanged();
        }
        if (inst->m_recentScores != source->m_recentScores) {
            inst->m_recentScores = source->m_recentScores;
            emit inst->recentScoresChanged();
        }
        if (inst->m_customSymbols != source->m_customSymbols) {
            inst->m_customSymbols = source->m_customSymbols;
            emit inst->customSymbolsChanged();
        }
        if (inst->m_extensionPacks != source->m_extensionPacks
            || inst->m_handwrittenGgufReady != source->m_handwrittenGgufReady
            || inst->m_audiverisReady != source->m_audiverisReady
            || inst->m_externalOmrReady != source->m_externalOmrReady
            || inst->m_omrProviderStatus != source->m_omrProviderStatus
            || inst->m_omrBillingChannels != source->m_omrBillingChannels
            || inst->m_activeBillingOrder != source->m_activeBillingOrder
            || inst->m_lastPurchasedKey != source->m_lastPurchasedKey
            || inst->m_lastPurchasedActivated != source->m_lastPurchasedActivated
            || inst->m_downloadingExtension != source->m_downloadingExtension
            || inst->m_activeExtensionId != source->m_activeExtensionId
            || inst->m_extensionProgress != source->m_extensionProgress) {
            inst->m_extensionPacks = source->m_extensionPacks;
            inst->m_handwrittenGgufReady = source->m_handwrittenGgufReady;
            inst->m_audiverisReady = source->m_audiverisReady;
            inst->m_externalOmrReady = source->m_externalOmrReady;
            inst->m_omrProviderStatus = source->m_omrProviderStatus;
            inst->m_omrBillingChannels = source->m_omrBillingChannels;
            inst->m_activeBillingOrder = source->m_activeBillingOrder;
            inst->m_lastPurchasedKey = source->m_lastPurchasedKey;
            inst->m_lastPurchasedActivated = source->m_lastPurchasedActivated;
            inst->m_downloadingExtension = source->m_downloadingExtension;
            inst->m_activeExtensionId = source->m_activeExtensionId;
            inst->m_extensionProgress = source->m_extensionProgress;
            emit inst->extensionsStateChanged();
        }

    }
}

QString GracefulMelodyController::formatBarLabel(int barNo, bool shortForm) const
{
    if (barNo <= 0) {
        if (shortForm) {
            return trText(QStringLiteral("弱起"), QStringLiteral("Pickup"));
        }
        return trText(QStringLiteral("弱起小节"), QStringLiteral("Pickup bar"));
    }
    if (shortForm) {
        return QStringLiteral("m.%1").arg(barNo);
    }
    return trText(QStringLiteral("第 %1 小节"), QStringLiteral("Bar %1")).arg(barNo);
}

QString GracefulMelodyController::currentMeasureLabel() const
{
    return formatBarLabel(m_currentMeasure, true);
}

QString GracefulMelodyController::selectionRangeLabel() const
{
    if (m_selectedStartBar > 0 && m_selectedEndBar >= m_selectedStartBar) {
        const int b1 = selectedStartBar();
        const int b2 = selectedEndBar();
        if (m_selectedStartBar == m_selectedEndBar) {
            return trText(QStringLiteral("画布已框选：%1"), QStringLiteral("Canvas selection: %1")).arg(formatBarLabel(b1, false));
        }
        const QString s1 = b1 <= 0 ? (trText(QStringLiteral("弱起"), QStringLiteral("Pickup"))) : QString::number(b1);
        const QString s2 = b2 <= 0 ? (trText(QStringLiteral("弱起"), QStringLiteral("Pickup"))) : QString::number(b2);
        if (b1 <= 0 && b2 > 0) {
            return trText(QStringLiteral("画布已框选：弱起–第 %1 小节"), QStringLiteral("Canvas selection: Pickup–Bar %1")).arg(s2);
        }
        return trText(QStringLiteral("画布已框选：第 %1–%2 小节"), QStringLiteral("Canvas selection: Bars %1–%2")).arg(s1, s2);
    }
    return QString();
}

void GracefulMelodyController::setPreferSaveAsCopy(bool v)
{
    if (m_preferSaveAsCopy == v) return;
    m_preferSaveAsCopy = v;
    emit shellStateChanged();
    broadcastStateToAllInstances(this);
}

bool GracefulMelodyController::loadOnboardingDismissed() const
{
    QFile f(userDataRoot() + QStringLiteral("/studio_prefs.json"));
    if (!f.open(QIODevice::ReadOnly)) return false;
    const QJsonDocument doc = QJsonDocument::fromJson(f.readAll());
    return doc.isObject() && doc.object().value(QStringLiteral("onboarding_v1_dismissed")).toBool(false);
}

void GracefulMelodyController::setShowOnboardingModal(bool v)
{
    bool changed = (m_showOnboardingModal != v);
    m_showOnboardingModal = v;
    if (v) {
        if (m_showAboutModal) { m_showAboutModal = false; changed = true; }
        if (m_showExtensionsModal) { m_showExtensionsModal = false; changed = true; }
    }
    if (!changed) return;
    emit shellStateChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::dismissOnboarding()
{
    const QString prefsPath = userDataRoot() + QStringLiteral("/studio_prefs.json");
    QJsonObject obj;
    QFile rf(prefsPath);
    if (rf.open(QIODevice::ReadOnly)) {
        const QJsonDocument doc = QJsonDocument::fromJson(rf.readAll());
        if (doc.isObject()) obj = doc.object();
        rf.close();
    }
    obj[QStringLiteral("onboarding_v1_dismissed")] = true;
    writeAtomic(prefsPath, QJsonDocument(obj).toJson(QJsonDocument::Indented));
    setShowOnboardingModal(false);
}

qint64 GracefulMelodyController::inPlaceUndoCompressedBytes() const
{
    return sumCompressedBytes(sharedInPlaceUndo()) + sumCompressedBytes(sharedInPlaceRedo());
}

void GracefulMelodyController::setShowExtensionsModal(bool v)
{
    if (m_showExtensionsModal == v) return;
    m_showExtensionsModal = v;
    if (v) {
        m_showAboutModal = false;
        m_showOnboardingModal = false;
        refreshExtensionPacks();
    }
    emit shellStateChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::setActiveMode(int mode)
{
    if (m_activeMode == mode) return;
    m_activeMode = mode;
    if (!m_sidecarBusy) {
        m_sidecarError.clear();
        m_sidecarMessage.clear();
        emit sidecarStateChanged();
    }
    if (!m_statusBanner.isEmpty()) {
        m_statusBanner.clear();
        m_lastEditLatencyMs = 0.0;
        emit statusBannerChanged();
    }
    emit shellStateChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::setShowClassicMenu(bool v)
{
    if (m_showClassicMenu == v) return;
    m_showClassicMenu = v;
    emit shellStateChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::setShowAboutModal(bool v)
{
    if (m_showAboutModal == v) return;
    m_showAboutModal = v;
    if (v) {
        m_showExtensionsModal = false;
        m_showOnboardingModal = false;
    }
    emit shellStateChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::setShowOmrCompare(bool v)
{
    if (m_showOmrCompare == v) return;
    m_showOmrCompare = v;
    emit shellStateChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::setShowHistoryTab(bool v)
{
    if (m_showHistoryTab == v) return;
    m_showHistoryTab = v;
    emit shellStateChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::setStudioPanelVisible(bool v)
{
    if (m_studioPanelVisible == v) return;
    m_studioPanelVisible = v;
    emit shellStateChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::setStatusBanner(const QString& msg, double latencyMs)
{
    m_statusBanner = msg;
    m_lastEditLatencyMs = latencyMs;
    emit statusBannerChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::undo()
{
    if (m_sidecarBusy) return;
    // B12-R6-01: Any sibling controller entry (TitleBar/QuickBar/StudioPanel) delegates controller-managed undo
    // directly to the scanOwner so broadcastStateToAllInstances never overwrites m_scanChecks with a stale copy!
    if (!sharedInPlaceUndo().isEmpty() && m_preferControllerUndo) {
        if (auto* owner = sharedInPlaceUndo().last().scanOwner.data(); owner && owner != this && owner->hasScore()) {
            owner->undo();
            return;
        }
    }
    QElapsedTimer timer;
    timer.start();
    INotationPtr notation = globalContext() ? globalContext()->currentNotation() : nullptr;
    const int curNativeIdx = (notation && notation->undoStack())
        ? static_cast<int>(notation->undoStack()->currentStateIndex())
        : -1;
    const bool topSessionUndoMatches = !sharedInPlaceUndo().isEmpty()
        && sharedInPlaceUndo().last().compressedXml.isEmpty()
        && sharedInPlaceUndo().last().hasScanChecks
        && sharedInPlaceUndo().last().nativeStateIdx == curNativeIdx;
    if (!topSessionUndoMatches && notation && notation->interaction() && notation->undoStack() && notation->undoStack()->canUndo()) {
        {
            QScopedValueRollback<bool> guard(sharedInNativeUndoRedo(), true);
            notation->interaction()->undo();
        }
        const double ms = timer.nsecsElapsed() / 1e6;
        for (auto* peer : activeInstances()) {
            if (peer && peer->m_inited) peer->refreshUndoState();
        }
        refreshScoreState();
        setStatusBanner(trText(QStringLiteral("已撤销"), QStringLiteral("Undone")), ms);
        return;
    }
    if (!sharedInPlaceUndo().isEmpty() && m_hasScore) {
        auto master = globalContext() ? globalContext()->currentMasterNotation() : nullptr;
        if (!master || !notation || notation != master->notation()) {
            setStatusBanner(trText(QStringLiteral("请先切回「总谱」标签页再执行原位撤销"), QStringLiteral("Switch to the Full Score tab to undo in-place action")));
            return;
        }
        const int curPos = m_currentMeasurePos;
        const int curStaff = m_currentStaffIndex;
        const InPlaceUndoSnapshot& peekSnap = sharedInPlaceUndo().last();
        const bool isXmlSnap = !peekSnap.compressedXml.isEmpty();
        QByteArray rawUndoXml;
        InPlaceUndoSnapshot reverseRedoSnap;
        if (isXmlSnap) {
            rawUndoXml = unpackInPlaceSnapshot(peekSnap);
            if (!readableScoreXml(rawUndoXml)) {
                setStatusBanner(trText(QStringLiteral("撤销快照数据不完整，已中止原位撤销"), QStringLiteral("Undo snapshot is incomplete or corrupted; aborted")),
                                timer.nsecsElapsed() / 1e6);
                return;
            }
            QByteArray curBytes;
            const QString curXmlPath = exportMasterScoreTempXml();
            if (!curXmlPath.isEmpty()) {
                QFile cf(curXmlPath);
                if (cf.open(QIODevice::ReadOnly)) curBytes = cf.readAll();
                QFile::remove(curXmlPath);
            }
            // B12-12: Unconditionally require valid non-empty XML AND lossless compression BEFORE mutating project or either stack!
            if (!buildInPlaceXmlSnapshot(reverseRedoSnap, curBytes, peekSnap.label, curPos, curStaff,
                                         peekSnap.removedScanChecks, peekSnap.hasScanChecks,
                                         peekSnap.scanSessionToken, peekSnap.scanOwner ? peekSnap.scanOwner.data() : this)) {
                setStatusBanner(trText(QStringLiteral("无法捕获完整当前乐谱快照，已中止原位撤销"), QStringLiteral("Failed to capture valid current snapshot; in-place undo aborted")),
                                timer.nsecsElapsed() / 1e6);
                return;
            }
        } else {
            if (!buildSessionChecksSnapshot(reverseRedoSnap, peekSnap.label, curPos, curStaff,
                                            peekSnap.removedScanChecks, peekSnap.scanSessionToken, curNativeIdx,
                                            peekSnap.scanOwner ? peekSnap.scanOwner.data() : this)) {
                return;
            }
        }
        bool ok = true;
        if (isXmlSnap) {
            ok = applyMusicXmlBytesInPlace(rawUndoXml, peekSnap.label, false, peekSnap.measurePos, peekSnap.staffIdx);
        }
        const double ms = timer.nsecsElapsed() / 1e6;
        if (ok) {
            const InPlaceUndoSnapshot snap = sharedInPlaceUndo().takeLast();
            // B12-R3-02: Restore ONLY checks removed by this transaction within the SAME scan session!
            if (snap.hasScanChecks && snap.scanSessionToken == sharedScanSessionToken()) {
                auto* scanTarget = snap.scanOwner ? snap.scanOwner.data() : this;
                for (const auto& rc : snap.removedScanChecks) {
                    const int pos = std::clamp(rc.first, 0, static_cast<int>(scanTarget->m_scanChecks.size()));
                    scanTarget->m_scanChecks.insert(pos, rc.second);
                }
                scanTarget->m_readinessReport.clear();
                scanTarget->updateActiveScanHighlight(false);
                emit scanTarget->sidecarStateChanged();
                broadcastStateToAllInstances(scanTarget);
            }
            appendInPlaceSnapshot(sharedInPlaceRedo(), std::move(reverseRedoSnap));
            for (auto* peer : activeInstances()) {
                if (peer && peer->m_inited) peer->refreshUndoState();
            }
            setStatusBanner(trText(QStringLiteral("已撤销：%1"), QStringLiteral("Undone: %1")).arg(snap.label),
                            ms);
        } else {
            for (auto* peer : activeInstances()) {
                if (peer && peer->m_inited) peer->refreshUndoState();
            }
            setStatusBanner(trText(QStringLiteral("原位撤销失败"), QStringLiteral("In-place undo failed")), ms);
        }
        return;
    }
    if (dispatcher()) {
        dispatcher()->dispatch("undo");
    }
    const double ms = timer.nsecsElapsed() / 1e6;
    refreshUndoState();
    refreshScoreState();
    setStatusBanner(trText(QStringLiteral("已撤销"), QStringLiteral("Undone")), ms);
}

void GracefulMelodyController::redo()
{
    if (m_sidecarBusy) return;
    // B12-R6-01: Any sibling controller entry (TitleBar/QuickBar/StudioPanel) delegates controller-managed redo
    // directly to the scanOwner so broadcastStateToAllInstances never overwrites m_scanChecks with a stale copy!
    if (!sharedInPlaceRedo().isEmpty() && m_preferControllerRedo) {
        if (auto* owner = sharedInPlaceRedo().last().scanOwner.data(); owner && owner != this && owner->hasScore()) {
            owner->redo();
            return;
        }
    }
    QElapsedTimer timer;
    timer.start();
    INotationPtr notation = globalContext() ? globalContext()->currentNotation() : nullptr;
    const int curNativeIdx = (notation && notation->undoStack())
        ? static_cast<int>(notation->undoStack()->currentStateIndex())
        : -1;
    const bool topSessionRedoMatches = !sharedInPlaceRedo().isEmpty()
        && sharedInPlaceRedo().last().compressedXml.isEmpty()
        && sharedInPlaceRedo().last().hasScanChecks
        && sharedInPlaceRedo().last().nativeStateIdx == curNativeIdx;
    if (!topSessionRedoMatches && notation && notation->interaction() && notation->undoStack() && notation->undoStack()->canRedo()) {
        {
            QScopedValueRollback<bool> guard(sharedInNativeUndoRedo(), true);
            notation->interaction()->redo();
        }
        const double ms = timer.nsecsElapsed() / 1e6;
        for (auto* peer : activeInstances()) {
            if (peer && peer->m_inited) peer->refreshUndoState();
        }
        refreshScoreState();
        setStatusBanner(trText(QStringLiteral("已重做"), QStringLiteral("Redone")), ms);
        return;
    }
    if (!sharedInPlaceRedo().isEmpty() && m_hasScore) {
        auto master = globalContext() ? globalContext()->currentMasterNotation() : nullptr;
        if (!master || !notation || notation != master->notation()) {
            setStatusBanner(trText(QStringLiteral("请先切回「总谱」标签页再执行原位重做"), QStringLiteral("Switch to the Full Score tab to redo in-place action")));
            return;
        }
        const int curPos = m_currentMeasurePos;
        const int curStaff = m_currentStaffIndex;
        const InPlaceUndoSnapshot& peekSnap = sharedInPlaceRedo().last();
        const bool isXmlSnap = !peekSnap.compressedXml.isEmpty();
        QByteArray rawRedoXml;
        InPlaceUndoSnapshot reverseUndoSnap;
        if (isXmlSnap) {
            rawRedoXml = unpackInPlaceSnapshot(peekSnap);
            if (!readableScoreXml(rawRedoXml)) {
                setStatusBanner(trText(QStringLiteral("重做快照数据不完整，已中止原位重做"), QStringLiteral("Redo snapshot is incomplete or corrupted; aborted")),
                                timer.nsecsElapsed() / 1e6);
                return;
            }
            QByteArray curBytes;
            const QString curXmlPath = exportMasterScoreTempXml();
            if (!curXmlPath.isEmpty()) {
                QFile cf(curXmlPath);
                if (cf.open(QIODevice::ReadOnly)) curBytes = cf.readAll();
                QFile::remove(curXmlPath);
            }
            // B12-12: Unconditionally require valid non-empty XML AND lossless compression BEFORE mutating project or either stack!
            if (!buildInPlaceXmlSnapshot(reverseUndoSnap, curBytes, peekSnap.label, curPos, curStaff,
                                         peekSnap.removedScanChecks, peekSnap.hasScanChecks,
                                         peekSnap.scanSessionToken, peekSnap.scanOwner ? peekSnap.scanOwner.data() : this)) {
                setStatusBanner(trText(QStringLiteral("无法捕获完整当前乐谱快照，已中止原位重做"), QStringLiteral("Failed to capture valid current snapshot; in-place redo aborted")),
                                timer.nsecsElapsed() / 1e6);
                return;
            }
        } else {
            if (!buildSessionChecksSnapshot(reverseUndoSnap, peekSnap.label, curPos, curStaff,
                                            peekSnap.removedScanChecks, peekSnap.scanSessionToken, curNativeIdx,
                                            peekSnap.scanOwner ? peekSnap.scanOwner.data() : this)) {
                return;
            }
        }
        bool ok = true;
        if (isXmlSnap) {
            ok = applyMusicXmlBytesInPlace(rawRedoXml, peekSnap.label, false, peekSnap.measurePos, peekSnap.staffIdx);
        }
        const double ms = timer.nsecsElapsed() / 1e6;
        if (ok) {
            const InPlaceUndoSnapshot snap = sharedInPlaceRedo().takeLast();
            // B12-R3-02: Re-apply ONLY the check removals from this transaction within the SAME scan session!
            if (snap.hasScanChecks && snap.scanSessionToken == sharedScanSessionToken()) {
                auto* scanTarget = snap.scanOwner ? snap.scanOwner.data() : this;
                for (const auto& rc : snap.removedScanChecks) {
                    const QVariantMap targetMap = rc.second.toMap();
                    for (int idx = 0; idx < scanTarget->m_scanChecks.size(); ++idx) {
                        if (sameScanCheckItem(scanTarget->m_scanChecks[idx].toMap(), targetMap)) {
                            scanTarget->m_scanChecks.removeAt(idx);
                            break;
                        }
                    }
                }
                scanTarget->m_readinessReport.clear();
                scanTarget->updateActiveScanHighlight(false);
                emit scanTarget->sidecarStateChanged();
                broadcastStateToAllInstances(scanTarget);
            }
            appendInPlaceSnapshot(sharedInPlaceUndo(), std::move(reverseUndoSnap));
            for (auto* peer : activeInstances()) {
                if (peer && peer->m_inited) peer->refreshUndoState();
            }
            setStatusBanner(trText(QStringLiteral("已重做：%1"), QStringLiteral("Redone: %1")).arg(snap.label),
                            ms);
        } else {
            for (auto* peer : activeInstances()) {
                if (peer && peer->m_inited) peer->refreshUndoState();
            }
            setStatusBanner(trText(QStringLiteral("原位重做失败"), QStringLiteral("In-place redo failed")), ms);
        }
        return;
    }
    if (dispatcher()) {
        dispatcher()->dispatch("redo");
    }
    const double ms = timer.nsecsElapsed() / 1e6;
    refreshUndoState();
    refreshScoreState();
    setStatusBanner(trText(QStringLiteral("已重做"), QStringLiteral("Redone")), ms);
}

bool GracefulMelodyController::applyMusicXmlBytesInPlace(
    const QByteArray& xmlBytes, const QString& actionLabel, bool pushUndo, int restoreMeasurePos, int restoreStaffIdx,
    const QList<QPair<int, QVariant>>& removedScanChecks, bool hasScanChecks, quint64 scanSessionToken)
{
    if (!globalContext() || !projectCreator() || !readableScoreXml(xmlBytes)) {
        return false;
    }
    auto curProject = globalContext()->currentProject();
    auto curMaster = globalContext()->currentMasterNotation();
    auto curNotation = globalContext()->currentNotation();
    if (!curProject || !curMaster || !curNotation || curNotation != curMaster->notation()) {
        return false;
    }

    const int prevPos = restoreMeasurePos > 0 ? restoreMeasurePos : m_currentMeasurePos;
    const int prevStaff = restoreStaffIdx >= 0 ? restoreStaffIdx : m_currentStaffIndex;
    const muse::io::path_t origPath = curProject->path();
    const bool wasNew = curProject->isNewlyCreated();

    InPlaceUndoSnapshot beforeSnap;
    if (pushUndo) {
        QByteArray beforeBytes;
        const QString beforePath = exportMasterScoreTempXml();
        if (!beforePath.isEmpty()) {
            QFile bf(beforePath);
            if (bf.open(QIODevice::ReadOnly)) {
                beforeBytes = bf.readAll();
            }
            QFile::remove(beforePath);
        }
        const QString lbl = actionLabel.trimmed().isEmpty()
            ? (trText(QStringLiteral("谱务操作"), QStringLiteral("Score Action")))
            : actionLabel.trimmed();
        // B12-12: Unconditionally require valid non-empty XML AND lossless compressed snapshot BEFORE creating/replacing project!
        if (!buildInPlaceXmlSnapshot(beforeSnap, beforeBytes, lbl, prevPos, prevStaff,
                                     removedScanChecks, hasScanChecks, scanSessionToken,
                                     hasScanChecks ? this : nullptr)) {
            return false;
        }
    }

    const QString tmpDir = QDir::tempPath() + QStringLiteral("/graceful_melody_live");
    QDir().mkpath(tmpDir);
    const QString tmpPath = tmpDir + QStringLiteral("/inplace_%1.musicxml").arg(QUuid::createUuid().toString(QUuid::Id128).left(12));
    if (!writeAtomic(tmpPath, xmlBytes)) {
        return false;
    }

    auto nextProject = projectCreator()->newProject(iocContext());
    if (!nextProject) {
        QFile::remove(tmpPath);
        return false;
    }
    const Ret ret = nextProject->load(muse::io::path_t(tmpPath), mu::project::OpenParams(), "musicxml");
    QFile::remove(tmpPath);
    if (!ret) {
        return false;
    }

    // O04: Mark newly-created BEFORE restoring non-empty origPath so Save-As still sees the original OMR path!
    if (origPath.empty() || wasNew) {
        nextProject->markAsNewlyCreated();
    }
    if (!origPath.empty()) {
        nextProject->setPath(origPath);
    }
    nextProject->markAsUnsaved();

    if (pushUndo) {
        appendInPlaceSnapshot(sharedInPlaceUndo(), std::move(beforeSnap));
        sharedInPlaceRedo().clear();
    }

    {
        QScopedValueRollback<bool> guard(sharedInPlaceReloading(), true);
        globalContext()->setCurrentProject(nextProject);
    }

    // Restore viewport/measure position cleanly without spamming status banner
    if (auto notation = globalContext()->currentNotation(); notation && notation->elements() && notation->interaction()) {
        if (Score* score = notation->elements()->msScore()) {
            const int targetIdx = std::clamp(prevPos - 1, 0, std::max(0, m_measureCount - 1));
            const int targetStaff = std::clamp(prevStaff, 0, std::max(0, static_cast<int>(score->nstaves()) - 1));
            auto* m = score->firstMeasure();
            for (int i = 0; m && i < targetIdx; ++i) m = m->nextMeasure();
            if (m) {
                notation->interaction()->clearSelection();
                notation->interaction()->select({ m }, SelectType::SINGLE, static_cast<staff_idx_t>(targetStaff));
                notation->interaction()->showItem(m, targetStaff);
            }
        }
    }

    refreshScoreState();
    for (auto* peer : activeInstances()) {
        if (peer && peer->m_inited) peer->refreshUndoState();
    }
    scheduleRecoveryAutosave();
    return true;
}

void GracefulMelodyController::updateActiveScanHighlight(bool syncPage)
{
    QVariantMap next;
    next[QStringLiteral("valid")] = false;

    if (!m_omrComparePages.isEmpty() && (!m_omrMeasureBboxes.isEmpty() || !m_omrMeasureConfidence.isEmpty())) {
        const int targetPos = std::max(1, m_currentMeasurePos);
        const int targetLabel = m_currentMeasure;

        auto findMatch = [&](const QVariantList& list) -> QVariantMap {
            // Pass 1: exact 1-based physical bar_position when present (zero ambiguity on pickup bars!)
            for (const auto& v : list) {
                const auto m = v.toMap();
                const auto bb = m.value(QStringLiteral("bbox")).toList();
                if (bb.size() != 4 || !m.contains(QStringLiteral("bar_position"))) continue;
                if (m.value(QStringLiteral("bar_position"), -1).toInt() == targetPos) {
                    return m;
                }
            }
            // Pass 2: legacy payload without bar_position — if pickup (measure==0) is present, match printed label >= 0 first
            bool hasPickupEntry = false;
            for (const auto& v : list) {
                if (v.toMap().value(QStringLiteral("measure"), -1).toInt() == 0) {
                    hasPickupEntry = true;
                    break;
                }
            }
            if (hasPickupEntry && targetLabel >= 0) {
                for (const auto& v : list) {
                    const auto m = v.toMap();
                    const auto bb = m.value(QStringLiteral("bbox")).toList();
                    if (bb.size() != 4) continue;
                    if (m.value(QStringLiteral("measure"), -1).toInt() == targetLabel) {
                        return m;
                    }
                }
            }
            for (const auto& v : list) {
                const auto m = v.toMap();
                const auto bb = m.value(QStringLiteral("bbox")).toList();
                if (bb.size() != 4) continue;
                if (m.value(QStringLiteral("measure"), -1).toInt() == targetPos) {
                    return m;
                }
            }
            if (targetLabel >= 0) {
                for (const auto& v : list) {
                    const auto m = v.toMap();
                    const auto bb = m.value(QStringLiteral("bbox")).toList();
                    if (bb.size() != 4) continue;
                    if (m.value(QStringLiteral("measure"), -1).toInt() == targetLabel) {
                        return m;
                    }
                }
            }
            return {};
        };

        QVariantMap hit = findMatch(m_omrMeasureBboxes);
        if (hit.isEmpty()) hit = findMatch(m_omrMeasureConfidence);
        if (!hit.isEmpty()) {
            const auto bb = hit.value(QStringLiteral("bbox")).toList();
            const double x0 = std::clamp(bb[0].toDouble(), 0.0, 1.0);
            const double y0 = std::clamp(bb[1].toDouble(), 0.0, 1.0);
            const double x1 = std::clamp(bb[2].toDouble(), 0.0, 1.0);
            const double y1 = std::clamp(bb[3].toDouble(), 0.0, 1.0);
            if (x1 > x0 && y1 > y0) {
                const int pageIdx = std::clamp(hit.value(QStringLiteral("page"), 0).toInt(), 0,
                                               static_cast<int>(m_omrComparePages.size()) - 1);
                const int barPos = hit.value(QStringLiteral("bar_position"), targetPos).toInt();
                const int hitMeas = hit.contains(QStringLiteral("measure"))
                    ? hit.value(QStringLiteral("measure")).toInt()
                    : (targetLabel >= 0 ? targetLabel : barPos);
                next[QStringLiteral("valid")] = true;
                next[QStringLiteral("measure")] = hitMeas;
                next[QStringLiteral("bar_position")] = barPos;
                next[QStringLiteral("page")] = pageIdx;
                next[QStringLiteral("x")] = x0;
                next[QStringLiteral("y")] = y0;
                next[QStringLiteral("width")] = x1 - x0;
                next[QStringLiteral("height")] = y1 - y0;
                // Attach matching confidence level if present
                for (const auto& cv : m_omrMeasureConfidence) {
                    const auto cm = cv.toMap();
                    const bool byPos = cm.contains(QStringLiteral("bar_position"))
                        && cm.value(QStringLiteral("bar_position"), -1).toInt() == barPos;
                    const bool byMeas = cm.value(QStringLiteral("measure"), -1).toInt() == hitMeas;
                    if (byPos || byMeas) {
                        next[QStringLiteral("level")] = cm.value(QStringLiteral("level")).toString();
                        next[QStringLiteral("score")] = cm.value(QStringLiteral("score"), 0.0).toDouble();
                        break;
                    }
                }
                if (syncPage && m_showOmrCompare && pageIdx != m_omrComparePageIndex) {
                    m_omrComparePageIndex = pageIdx;
                    m_omrPreviewImagePath = m_omrComparePages[pageIdx].toString();
                    emit sidecarStateChanged();
                }
            }
        }
    }

    if (m_activeScanHighlight != next) {
        m_activeScanHighlight = next;
    }
}

void GracefulMelodyController::runRustRehearsalCountAsync()
{
    INotationPtr notation = globalContext() ? globalContext()->currentNotation() : nullptr;
    Score* score = (notation && notation->elements()) ? notation->elements()->msScore() : nullptr;
    if (!score) return;
    const int sRev = sharedScoreRevision();
    if (sharedRehearsalScanScore() == score && sharedRehearsalScanRev() == sRev) {
        return;
    }
    const QString rustExe = findRustBinary();
    if (rustExe.isEmpty()) return;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) return;

    sharedRehearsalScanScore() = score;
    sharedRehearsalScanRev() = sRev;
    terminateTrackedProcess(this, m_rustRehProc, m_rustRehTempXml);
    m_rustRehTempXml = xmlPath;
    auto* proc = new QProcess(this);
    m_rustRehProc = proc;
    connect(proc, &QProcess::errorOccurred, this, [this, proc, xmlPath](QProcess::ProcessError err) {
        if (err == QProcess::FailedToStart) {
            if (m_rustRehProc == proc) m_rustRehProc = nullptr;
            if (m_rustRehTempXml == xmlPath) m_rustRehTempXml.clear();
            proc->deleteLater();
            QFile::remove(xmlPath);
        }
    });
    connect(proc, &QProcess::finished, this, [this, proc, xmlPath, sRev](int exitCode, QProcess::ExitStatus exitStatus) {
        const QByteArray rawOut = proc->readAllStandardOutput();
        if (m_rustRehProc == proc) m_rustRehProc = nullptr;
        if (m_rustRehTempXml == xmlPath) m_rustRehTempXml.clear();
        proc->deleteLater();
        QFile::remove(xmlPath);
        if (sRev != sharedScoreRevision() || exitStatus != QProcess::NormalExit || exitCode != 0) return;
        const QJsonDocument doc = QJsonDocument::fromJson(rawOut);
        if (!doc.isObject()) return;
        const int cnt = doc.object().value(QStringLiteral("total_rehearsal_elements")).toInt(-1);
        if (cnt >= 0 && m_rehearsalLayerCount != cnt) {
            m_rehearsalLayerCount = cnt;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        }
    });
    proc->start(rustExe, { QStringLiteral("rehearsal-info"), xmlPath });
}

void GracefulMelodyController::toggleHistoryPanel()
{
    const bool historyVisible = m_studioPanelVisible && m_activeMode == 0 && m_showHistoryTab;
    setActiveMode(0);
    setShowHistoryTab(!historyVisible);
    if (!historyVisible) {
        setStudioPanelVisible(true);
    }
}

void GracefulMelodyController::toggleConcertPitch()
{
    if (!m_hasScore || !dispatcher()) return;
    const bool before = m_isConcertPitch;
    QElapsedTimer timer;
    timer.start();
    dispatcher()->dispatch("concert-pitch");
    const double ms = timer.nsecsElapsed() / 1e6;
    refreshScoreState();
    refreshUndoState();
    if (m_isConcertPitch != before) {
        setStatusBanner(m_isConcertPitch
                            ? (trText(QStringLiteral("已切换为实音总谱 (Concert Pitch)"), QStringLiteral("Switched to Concert Pitch (C Score)")))
                            : (trText(QStringLiteral("已切换为移调总谱 (Transposed Pitch)"), QStringLiteral("Switched to Transposed Pitch"))),
                        ms);
    }
}

void GracefulMelodyController::handleStudioMenuAction(const QString& actionId)
{
    if (actionId == QStringLiteral("gm-mode-intake")) {
        setActiveMode(1);
        setStudioPanelVisible(true);
        navigateToNotation();
    } else if (actionId == QStringLiteral("gm-mode-edit")) {
        setActiveMode(0);
        setShowHistoryTab(false);
        setStudioPanelVisible(true);
        navigateToNotation();
    } else if (actionId == QStringLiteral("gm-mode-split")) {
        setActiveMode(2);
        setStudioPanelVisible(true);
        navigateToNotation();
    } else if (actionId == QStringLiteral("gm-mode-jianpu")) {
        setActiveMode(3);
        setStudioPanelVisible(true);
        navigateToNotation();
    } else if (actionId == QStringLiteral("gm-mode-symbols")) {
        setActiveMode(4);
        setStudioPanelVisible(true);
        navigateToNotation();
    } else if (actionId == QStringLiteral("gm-toggle-studio-panel")) {
        toggleStudioPanel();
    } else if (actionId == QStringLiteral("gm-zoom-two-pages")) {
        triggerZoomTwoPages();
    } else if (actionId == QStringLiteral("gm-toggle-scan")) {
        if (m_showOmrCompare) {
            setShowOmrCompare(false);
        } else if (!m_omrPreviewImagePath.isEmpty()) {
            setShowOmrCompare(true);
        } else if (!m_omrInputFilePath.isEmpty()) {
            if (m_sidecarBusy) return;
            openCompareScanFile(m_omrInputFilePath);
        } else {
            if (m_sidecarBusy) return;
            const QString p = pickLocalFile(
                trText(QStringLiteral("选择原稿 PDF 或图片用于多页对照"), QStringLiteral("Select Original Scan PDF or Image")),
                QStringLiteral("Scans (*.pdf *.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp)"));
            if (!p.isEmpty()) openCompareScanFile(p);
        }
    } else if (actionId == QStringLiteral("gm-cue-generate")) {
        setActiveMode(2);
        setStudioPanelVisible(true);
        runCueNotesOnCurrent(QStringLiteral("generate"), 8, 2, !m_preferSaveAsCopy, m_cueAllowClef, m_cueIncludePercussion);
    } else if (actionId == QStringLiteral("gm-cue-strip")) {
        setActiveMode(2);
        setStudioPanelVisible(true);
        runCueNotesOnCurrent(QStringLiteral("strip"), 8, 2, !m_preferSaveAsCopy);
    } else if (actionId == QStringLiteral("gm-rust-validate")) {
        setActiveMode(0);
        setShowHistoryTab(false);
        setStudioPanelVisible(true);
        runRustTheoryCheck();
    } else if (actionId == QStringLiteral("gm-quick-pdf")) {
        exportCurrentScorePdfQuick();
    } else if (actionId == QStringLiteral("gm-repair-xml")) {
        if (m_sidecarBusy) return;
        const QString p = pickLocalFile(
            trText(QStringLiteral("选择需要容错修复的 MusicXML 文件"), QStringLiteral("Select MusicXML to Repair")),
            QStringLiteral("MusicXML (*.musicxml *.xml *.mxl)"));
        if (!p.isEmpty()) repairAndOpenXml(p);
    } else if (actionId == QStringLiteral("gm-open-extensions")) {
        setShowExtensionsModal(true);
    } else if (actionId == QStringLiteral("gm-open-about")) {
        setShowAboutModal(true);
    }
}

void GracefulMelodyController::toggleStudioPanel()
{
    setStudioPanelVisible(!m_studioPanelVisible);
}

void GracefulMelodyController::triggerOpenScore()
{
    if (dispatcher()) dispatcher()->dispatch("file-open");
}

void GracefulMelodyController::triggerNewScore()
{
    if (dispatcher()) dispatcher()->dispatch("file-new");
}

void GracefulMelodyController::triggerSaveScore()
{
    if (dispatcher()) dispatcher()->dispatch("file-save");
}

void GracefulMelodyController::triggerExportScore()
{
    if (dispatcher()) dispatcher()->dispatch("file-export");
}

bool GracefulMelodyController::isPlaying() const
{
    const auto state = globalContext() ? globalContext()->playbackState() : nullptr;
    return state && state->playbackStatus() == muse::audio::PlaybackStatus::Running;
}

void GracefulMelodyController::triggerPlayToggle()
{
    if (dispatcher() && m_hasScore) dispatcher()->dispatch("play");
}

void GracefulMelodyController::triggerNoteInput()
{
    if (dispatcher()) dispatcher()->dispatch("note-input");
    QTimer::singleShot(80, this, [this]() {
        refreshScoreState();
        emit playbackStateChanged();
    });
}

void GracefulMelodyController::triggerPartsDialog()
{
    if (dispatcher()) dispatcher()->dispatch("parts");
}

void GracefulMelodyController::triggerMixer()
{
    if (dispatcher()) dispatcher()->dispatch("toggle-mixer");
}

void GracefulMelodyController::triggerPalettes()
{
    if (dispatcher()) dispatcher()->dispatch("toggle-palettes");
}

void GracefulMelodyController::triggerInspector()
{
    if (dispatcher()) dispatcher()->dispatch("inspector");
}

void GracefulMelodyController::triggerZoomIn()
{
    if (dispatcher() && m_hasScore) dispatcher()->dispatch("zoomin");
}

void GracefulMelodyController::triggerZoomOut()
{
    if (dispatcher() && m_hasScore) dispatcher()->dispatch("zoomout");
}

void GracefulMelodyController::triggerZoomReset()
{
    if (dispatcher() && m_hasScore) dispatcher()->dispatch("zoom100");
}

void GracefulMelodyController::triggerZoomTwoPages()
{
    if (dispatcher() && m_hasScore) dispatcher()->dispatch("zoom-two-pages");
}

bool GracefulMelodyController::exportCurrentScorePdfTo(const QString& pdfPath)
{
    INotationPtr notation = globalContext() ? globalContext()->currentNotation() : nullptr;
    if (!notation || !writersRegister() || pdfPath.trimmed().isEmpty()) {
        return false;
    }
    if (!pdfDestination(pdfPath)) {
        setStatusBanner(trText(QStringLiteral("请选择 .pdf 扩展名，未写入文件"), QStringLiteral("Use a .pdf extension. No file was written.")));
        return false;
    }
    auto writer = writersRegister()->writer("pdf");
    if (!writer) {
        setStatusBanner(trText(QStringLiteral("内置 PDF 导出引擎不可用"), QStringLiteral("PDF writer unavailable")));
        return false;
    }

    QElapsedTimer timer;
    timer.start();
    mu::project::INotationWriter::Options opts;
    opts[mu::project::INotationWriter::OptionKey::UNIT_TYPE] = muse::Val(mu::project::INotationWriter::UnitType::PER_PART);

    muse::io::Buffer outFile;
    if (!outFile.open(muse::io::IODevice::WriteOnly)) {
        setStatusBanner(trText(QStringLiteral("无法写入目标 PDF 文件"), QStringLiteral("Cannot write PDF file")));
        return false;
    }
    const Ret ret = writer->write(notation, outFile, opts);
    outFile.close();
    const double ms = timer.nsecsElapsed() / 1e6;
    const QByteArray pdf = outFile.data().toQByteArrayNoCopy();
    QString writeErr;
    if (ret && completeScorePdf(pdf) && writeAtomic(pdfPath, pdf, &writeErr)) {
        setStatusBanner(trText(QStringLiteral("已导出 PDF：%1"), QStringLiteral("Exported PDF: %1")).arg(QFileInfo(pdfPath).fileName()),
                        ms);
        return true;
    }
    if (writeErr == QStringLiteral("READ_ONLY")) {
        setStatusBanner(trText(QStringLiteral("目标 PDF 为只读或被占用，请换路径保存或关闭预览器"), QStringLiteral("Target PDF is read-only or locked by another app")),
                        ms);
    } else if (!writeErr.isEmpty()) {
        setStatusBanner(trText(QStringLiteral("导出 PDF 失败：%1"), QStringLiteral("PDF export failed: %1")).arg(writeErr),
                        ms);
    } else {
        setStatusBanner(trText(QStringLiteral("导出 PDF 失败"), QStringLiteral("PDF export failed")), ms);
    }
    return false;
}

bool GracefulMelodyController::exportCurrentScorePdfQuick()
{
    if (!m_hasScore) {
        setStatusBanner(trText(QStringLiteral("请先打开一份乐谱"), QStringLiteral("Open a score first")));
        return false;
    }
    const auto revision = m_scoreRevision;
    QString baseName = m_scoreTitle.trimmed();
    if (baseName.isEmpty()) baseName = QStringLiteral("score");
    baseName.replace(QRegularExpression(QStringLiteral("[\\\\/:*?\"<>|]")), QStringLiteral("_"));
    const QString savePath = pickSaveFile(
        trText(QStringLiteral("按当前页面设置导出 PDF"), QStringLiteral("Export PDF with Score Page Settings")),
        baseName + QStringLiteral(".pdf"),
        QStringLiteral("PDF Document (*.pdf)"));
    if (savePath.isEmpty()) {
        return false;
    }
    if (revision != m_scoreRevision) {
        setStatusBanner(trText(QStringLiteral("乐谱已变化，请重新导出"), QStringLiteral("Score changed. Export again.")));
        return false;
    }
    if (exportCurrentScorePdfTo(savePath)) {
        revealFileInExplorer(savePath);
        return true;
    }
    return false;
}

void GracefulMelodyController::setOmrInputFilePath(const QString& path)
{
    const QString cleaned = QDir::fromNativeSeparators(path.trimmed());
    if (m_omrInputFilePath == cleaned || m_sidecarBusy) return;
    m_omrInputFilePath = cleaned;
    m_sidecarError.clear();
    m_sidecarMessage.clear();
    m_lastOmrOutputPath.clear();
    m_omrProgress = 0;
    m_compareBatch.clear();
    m_omrPageStarts.clear();
    m_scanChecks.clear();
    bumpScanSessionToken();
    m_omrMeasureConfidence.clear();
    m_omrMeasureBboxes.clear();
    m_activeScanHighlight.clear();
    m_omrOverallConfidence = -1.0;
    m_omrOriginalMeasureCount = 0;
    m_lastOmrSummary.clear();
    m_omrComparePages.clear();
    m_omrComparePageIndex = 0;
    m_omrPreviewImagePath.clear();
    m_showOmrCompare = false;
    emit scoreStateChanged();
    emit shellStateChanged();
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);
}

bool GracefulMelodyController::ensureUserSoundFontDirRegistered()
{
    if (!audioConfiguration()) {
        return false;
    }
    const QString sfDir = QDir::cleanPath(userDataRoot() + QStringLiteral("/soundfonts"));
    QDir().mkpath(sfDir);
    const muse::io::path_t targetPath(sfDir);
    muse::io::paths_t paths = audioConfiguration()->userSoundFontDirectories();
    for (const auto& existing : paths) {
        if (QDir::cleanPath(existing.toQString()).compare(sfDir, Qt::CaseInsensitive) == 0) {
            return true;
        }
    }
    paths.push_back(targetPath);
    audioConfiguration()->setUserSoundFontDirectories(paths);
    return true;
}

void GracefulMelodyController::batchExportSplitPartsAs(const QString& ext, const QString& labelZh, const QString& labelEn)
{
    if (m_sidecarBusy) return;
    if (m_splitPartItems.isEmpty()) {
        m_sidecarError = trText(QStringLiteral("请先拆分总谱后再批量导出"), QStringLiteral("Split a score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QPointer<GracefulMelodyController> self(this);
    const QString fmtLabel = trText(labelZh, labelEn);
    const QString outDir = QFileDialog::getExistingDirectory(
        nullptr,
        trText(QStringLiteral("选择批量导出全部声部 %1 的目录"), QStringLiteral("Select Folder for Batch Part %1")).arg(fmtLabel),
        QStandardPaths::writableLocation(QStandardPaths::DocumentsLocation));
    if (!self || outDir.isEmpty()) {
        return;
    }
    if (m_sidecarBusy || m_splitPartItems.isEmpty()) {
        return;
    }

    QJsonArray jobs;
    for (const QVariant& itemVar : m_splitPartItems) {
        const QVariantMap item = itemVar.toMap();
        const QString inXml = item.value(QStringLiteral("localPath")).toString();
        if (inXml.isEmpty() || QFileInfo(inXml).size() <= 0) {
            m_sidecarError = trText(QStringLiteral("分谱缺失，请重新拆分"), QStringLiteral("Missing part. Split again first."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QString partStem = QFileInfo(inXml).completeBaseName();
        QJsonObject job;
        job[QStringLiteral("in")] = QDir::fromNativeSeparators(inXml);
        job[QStringLiteral("out")] = QDir::fromNativeSeparators(outDir + QStringLiteral("/") + partStem + ext);
        if (QFileInfo::exists(job.value(QStringLiteral("out")).toString())) {
            m_sidecarError = trText(QStringLiteral("目标已有同名分谱，请选空目录：%1"), QStringLiteral("Part already exists. Choose an empty folder: %1")).arg(partStem);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        jobs.append(job);
    }
    if (jobs.isEmpty()) {
        m_sidecarError = trText(QStringLiteral("分谱文件尚未就绪，请稍候重试"), QStringLiteral("Split files not ready yet"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    const QString jobFile = userExportsDir() + QStringLiteral("/batch_export_jobs_%1.json").arg(QUuid::createUuid().toString(QUuid::Id128).left(8));
    if (!writeAtomic(jobFile, QJsonDocument(jobs).toJson(QJsonDocument::Compact))) {
        m_sidecarError = trText(QStringLiteral("无法写入批量导出任务文件"), QStringLiteral("Cannot write batch export job file"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }


    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在调用原生制谱内核批量导出 %1 份声部 %2…"),
                              QStringLiteral("Batch exporting %1 part %2…")).arg(jobs.size()).arg(fmtLabel);
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    terminateTrackedProcess(this, m_batchExportProc, m_batchExportJobFile);
    m_batchExportJobFile = jobFile;
    auto* proc = new QProcess(this);
    m_batchExportProc = proc;
    connect(proc, &QProcess::errorOccurred, this, [this, proc, jobFile, fmtLabel](QProcess::ProcessError err) {
        if (err == QProcess::FailedToStart) {
            const bool isCurrent = (m_batchExportProc == proc);
            if (isCurrent) m_batchExportProc = nullptr;
            if (m_batchExportJobFile == jobFile) m_batchExportJobFile.clear();
            QFile::remove(jobFile);
            proc->deleteLater();
            if (!isCurrent) return;
            m_sidecarBusy = false;
            m_sidecarError = trText(QStringLiteral("无法启动批量导出进程 (%1)"), QStringLiteral("Failed to start batch export process (%1)")).arg(fmtLabel);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        }
    });
    connect(proc, &QProcess::finished, this, [this, proc, jobFile, outDir, fmtLabel, jobs, count = jobs.size()](int exitCode, QProcess::ExitStatus status) {
        const bool isCurrent = (m_batchExportProc == proc);
        if (isCurrent) m_batchExportProc = nullptr;
        if (m_batchExportJobFile == jobFile) m_batchExportJobFile.clear();
        QFile::remove(jobFile);
        proc->deleteLater();
        if (!isCurrent) return;
        m_sidecarBusy = false;
        bool complete = status == QProcess::NormalExit && exitCode == 0;
        for (const auto& job : jobs) {
            QFile result(job.toObject().value(QStringLiteral("out")).toString());
            const bool pdf = result.fileName().endsWith(QStringLiteral(".pdf"));
            complete = complete && result.open(QIODevice::ReadOnly) && result.read(5).startsWith(pdf ? "%PDF-" : "PK");
        }
        if (complete) {
            m_sidecarMessage = trText(QStringLiteral("批量导出完成：已生成 %1 份声部 %2"),
                                      QStringLiteral("Batch exported %1 part %2")).arg(count).arg(fmtLabel);
            if (!qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR"))
                QDesktopServices::openUrl(QUrl::fromLocalFile(outDir));
        } else {
            m_sidecarError = trText(QStringLiteral("批量导出 %1 时部分声部失败"), QStringLiteral("Batch export failed (%1)")).arg(fmtLabel);
        }
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
    });
    proc->start(QCoreApplication::applicationFilePath(), { QStringLiteral("-j"), jobFile });
}

void GracefulMelodyController::batchExportSplitPartsPdf()
{
    batchExportSplitPartsAs(QStringLiteral(".pdf"), QStringLiteral("PDF"), QStringLiteral("PDFs"));
}

void GracefulMelodyController::batchExportSplitPartsMscz()
{
    batchExportSplitPartsAs(QStringLiteral(".mscz"), QStringLiteral("MuseScore (.mscz)"), QStringLiteral(".mscz files"));
}

void GracefulMelodyController::openSplitPartsFolder()
{
    if (!m_splitPartsDir.isEmpty() && QDir(m_splitPartsDir).exists()) {
        QDesktopServices::openUrl(QUrl::fromLocalFile(m_splitPartsDir));
    }
}

static bool isScanFile(const QString& ext)
{
    static const QStringList scans = { "pdf", "png", "jpg", "jpeg", "tif", "tiff", "bmp", "webp" };
    return scans.contains(ext);
}

bool GracefulMelodyController::acceptsFileDrop(const QUrl& url) const
{
    if (!url.isLocalFile() || m_sidecarBusy || m_showAboutModal || m_showExtensionsModal || m_showOnboardingModal) return false;
    const QFileInfo file(url.toLocalFile());
    const auto suffix = file.suffix().toLower();
    static const QStringList scores = { "mscz", "mscx", "musicxml", "xml", "mxl", "mid", "midi" };
    return file.isFile() && file.isReadable() && (isScanFile(suffix) || scores.contains(suffix));
}

void GracefulMelodyController::handleDroppedFile(const QString& pathOrUrl)
{
    const QString path = pathOrUrl.trimmed();
    const QUrl url = path.startsWith(QStringLiteral("file:"), Qt::CaseInsensitive) ? QUrl(path) : QUrl::fromLocalFile(path);
    if (!acceptsFileDrop(url)) return;
    const QString local = QDir::fromNativeSeparators(url.toLocalFile());
    const QString ext = QFileInfo(local).suffix().toLower();
    if (isScanFile(ext)) {
        setOmrInputFilePath(local);
        setActiveMode(1); // 识谱
        setStudioPanelVisible(true);
        setStatusBanner(trText(QStringLiteral("已载入待识别文件：%1（请在右侧选择引擎并点击识谱）"), QStringLiteral("Loaded scan for OMR: %1")).arg(QFileInfo(local).fileName()));
    } else {
        openScoreFile(local);
    }
}

void GracefulMelodyController::loadOmrCompareDemo(const QString& imagePath)
{
    if (m_sidecarBusy) return;
    if (!imagePath.isEmpty() && QFileInfo::exists(imagePath)) {
        if (QImage(imagePath).isNull()) {
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("原稿图片无法解码，请重新选择"), QStringLiteral("Cannot decode scan. Select another image."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        m_compareBatch.clear();
        m_sidecarError.clear();
        m_sidecarMessage.clear();
        const QString url = QUrl::fromLocalFile(imagePath).toString();
        m_omrPageStarts.clear();
        m_scanChecks.clear();
        bumpScanSessionToken();
        m_omrMeasureConfidence.clear();
        m_omrMeasureBboxes.clear();
        m_activeScanHighlight.clear();
        m_omrOverallConfidence = -1.0;
        m_omrOriginalMeasureCount = 0;
        m_lastOmrSummary.clear();
        m_omrComparePages = QVariantList{ url };
        m_omrComparePageIndex = 0;
        m_omrPreviewImagePath = url;
        m_showOmrCompare = true;
        emit scoreStateChanged();
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        emit shellStateChanged();
    }
}

bool GracefulMelodyController::locateScanCheck(int index, qreal viewWidth, qreal viewHeight)
{
    // Only this job's master score has a reliable mapping to these page images and global part_index values (O03).
    auto master = globalContext() ? globalContext()->currentMasterNotation() : nullptr;
    auto notation = globalContext() ? globalContext()->currentNotation() : nullptr;
    if (!master || !notation || notation != master->notation() || !notation->project() || !notation->interaction() || !notation->elements()
        || m_isNoteInput || m_omrOriginalMeasureCount != m_measureCount || index < 0 || index >= m_scanChecks.size()
        || m_omrComparePages.isEmpty()
        || QFileInfo(notation->project()->path().toQString()) != QFileInfo(m_lastOmrOutputPath)) {
        return false;
    }
    const QVariantMap checkMap = m_scanChecks[index].toMap();
    // B12-R4-02: Shared bar resolver (exact parity with single-pin confirm; rejects bar vs bar_position conflicts!)
    const int bar = resolveScanCheckBar(checkMap);
    if (bar < 1 || bar > m_measureCount) return false;
    Score* score = notation->elements()->msScore();
    auto* target = score ? score->firstMeasure() : nullptr;
    for (int i = 1; target && i < bar; ++i) target = target->nextMeasure();
    if (!target || !target->system() || !notation->viewState() || viewWidth < 50 || viewHeight < 50) return false;

    // v1.0.0-beta11 (Codex P03/P04): Strict 64-bit integer page validation on Stage 3.9 pin;
    // when valid, pin determines page independently without requiring m_omrPageStarts!
    bool hasPinPage = false;
    int page = 0;
    if (checkMap.contains(QStringLiteral("pin"))) {
        const QVariantMap pinMap = checkMap.value(QStringLiteral("pin")).toMap();
        const QVariant pv = pinMap.value(QStringLiteral("page"));
        qint64 page64 = -1;
        bool okInt = false;
        const int tid = pv.typeId();
        if (tid == QMetaType::Int || tid == QMetaType::LongLong || tid == QMetaType::UInt || tid == QMetaType::ULongLong) {
            if (tid == QMetaType::ULongLong) {
                const quint64 u = pv.toULongLong(&okInt);
                if (okInt && u < static_cast<quint64>(m_omrComparePages.size())) {
                    page64 = static_cast<qint64>(u);
                } else {
                    okInt = false;
                }
            } else {
                page64 = pv.toLongLong(&okInt);
            }
        }
        if (okInt && page64 >= 0 && page64 < static_cast<qint64>(m_omrComparePages.size())) {
            page = static_cast<int>(page64);
            hasPinPage = true;
        }
    }
    if (!hasPinPage) {
        if (m_omrPageStarts.isEmpty() || m_omrPageStarts.size() != m_omrComparePages.size()
            || m_omrPageStarts.first().toInt() != 1) {
            return false;
        }
        for (int i = 1; i < m_omrPageStarts.size(); ++i) {
            const int start = m_omrPageStarts[i].toInt();
            if (start <= m_omrPageStarts[i - 1].toInt() || start > m_measureCount) return false;
            if (start <= bar) page = i;
        }
    }
    // Keep the player's selection intact while checking the source.
    // O03/B12-07: Shared part resolver with accidental-glyph normalization (100% parity with single-pin confirm).
    int staff = 0;
    const int origPart = checkMap.value(QStringLiteral("part_index"), -1).toInt();
    const QString expPartName = checkMap.value(QStringLiteral("part_name")).toString().trimmed();
    const int part = resolveLiveScorePartIndex(score, origPart, expPartName);
    if (part < 0 || size_t(part) >= score->parts().size()) return false;
    if (part > 0) {
        for (int i = 0; i < part; ++i) staff += int(score->parts()[i]->nstaves());
    }
    // Explicit review navigation also works with automatic playback panning disabled.
    auto* system = target->system();
    if (staff >= int(score->nstaves()) || !system->staff(staff)) return false;
    const auto measureRect = target->canvasBoundingRect();
    auto rect = measureRect;
    const auto staffBox = system->staff(staff)->bbox();
    const double space = score->style().spatium();
    double upper = system->staffCanvasYpage(staff) - 3.5 * space;
    double lower = upper + staffBox.height() + 7.0 * space;
    for (auto* seg = target->first(SegmentType::ChordRest); seg; seg = seg->next(SegmentType::ChordRest)) {
        for (auto track = staff2track(staff); track < staff2track(staff + 1); ++track) {
            auto* item = seg->element(track);
            if (!item || !item->isChord()) continue;
            for (const auto* note : toChord(item)->notes()) {
                const auto head = note->canvasBoundingRect();
                upper = std::min(upper, double(head.top()) - (note->accidental() ? 3.0 : 1.5) * space);
                lower = std::max(lower, double(head.bottom()) + 1.5 * space);
            }
        }
    }
    rect.setTop(upper);
    rect.setHeight(lower - upper);
    auto state = notation->viewState();
    auto matrix = state->matrix();
    if (matrix.m11() <= 0 || matrix.m22() <= 0) return false;
    auto mapped = matrix.map(rect);
    auto offset = [](double pos, double extent, double viewport) {
        if (extent > viewport - 32.0) return 16.0 - pos;
        if (pos < 16.0 || pos + extent > viewport - 16.0)
            return (viewport - extent) / 2.0 - pos;
        return 0.0;
    };
    const double dx = offset(mapped.x(), mapped.width(), viewWidth);
    const double dy = offset(mapped.y(), mapped.height(), viewHeight);
    if (dx != 0 || dy != 0) {
        matrix.translate(dx / matrix.m11(), dy / matrix.m22());
        state->setMatrix(matrix, nullptr);
        mapped = state->matrix().map(rect);
    }
    m_omrComparePageIndex = page;
    m_omrPreviewImagePath = m_omrComparePages[page].toString();
    emit scanCheckLocated(mapped.x(), mapped.y(), mapped.width(), mapped.height());
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);
    return true;
}

bool GracefulMelodyController::dismissScanCheck(int index)
{
    auto master = globalContext() ? globalContext()->currentMasterNotation() : nullptr;
    auto notation = globalContext() ? globalContext()->currentNotation() : nullptr;
    if (m_sidecarBusy || !master || !notation || notation != master->notation()
        || index < 0 || index >= m_scanChecks.size()) {
        return false;
    }
    const QVariantMap item = m_scanChecks[index].toMap();
    // Preserve strict XML parity: GSCORE_UNCERTAIN markers must be confirmed via "Clear ?" (runStripOmrUncertainOnCurrent).
    if (item.value(QStringLiteral("kind")).toString().trimmed().toLower() == QStringLiteral("uncertain")) {
        setStatusBanner(trText(QStringLiteral("模糊存疑记号需点击「清除存疑」确认并写入乐谱"), QStringLiteral("Uncertain markers must be cleared via 'Clear ?' to update the score")));
        return false;
    }
    m_scanChecks.removeAt(index);
    // O02: Clear stale stage-readiness cache & matching readiness banners so cleared checks never leave outdated BLOCKED summary!
    if (!m_readinessReport.isEmpty()) {
        m_readinessReport.clear();
        m_sidecarMessage.clear();
        m_statusBanner.clear();
        emit statusBannerChanged();
    }
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);
    return true;
}

void GracefulMelodyController::setCueAllowClef(bool v)
{
    if (m_cueAllowClef == v) return;
    m_cueAllowClef = v;
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::setCueIncludePercussion(bool v)
{
    if (m_cueIncludePercussion == v) return;
    m_cueIncludePercussion = v;
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::setOmrComparePage(int index)
{
    if (m_omrComparePages.isEmpty()) return;
    const int clamped = std::clamp(index, 0, static_cast<int>(m_omrComparePages.size()) - 1);
    m_omrComparePageIndex = clamped;
    m_omrPreviewImagePath = m_omrComparePages[clamped].toString();
    // Pan without replacing the musician's selection or leaving note-input mode.
    // A separately loaded comparison or an edited bar count has no safe mapping.
    if (m_omrPageStarts.size() == m_omrComparePages.size() && m_omrOriginalMeasureCount == m_measureCount) {
        auto notation = globalContext() ? globalContext()->currentNotation() : nullptr;
        Score* score = notation && notation->elements() ? notation->elements()->msScore() : nullptr;
        const int first = m_omrPageStarts[clamped].toInt();
        if (score && notation->interaction() && notation->project() && !m_isNoteInput
            && QFileInfo(notation->project()->path().toQString()) == QFileInfo(m_lastOmrOutputPath)
            && first > 0 && first <= m_measureCount) {
            auto* m = score->firstMeasure();
            for (int i = 1; m && i < first; ++i) m = m->nextMeasure();
            if (m) {
                auto* last = m;
                while (last->nextMeasure() && last->nextMeasure()->system() == m->system()) {
                    last = last->nextMeasure();
                }
                notation->interaction()->showItem(last);
                notation->interaction()->showItem(m);
            }
        }
    }
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::openCompareScanFile(const QString& filePath)
{
    if (m_sidecarBusy) return;
    if (filePath.trimmed().isEmpty() || !QFileInfo(filePath).isFile()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("原稿文件不存在，请重新选择"), QStringLiteral("Scan not found. Please choose it again."));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString ext = QFileInfo(filePath).suffix().toLower();
    if (ext == QStringLiteral("png") || ext == QStringLiteral("jpg") || ext == QStringLiteral("jpeg") || ext == QStringLiteral("bmp")) {
        loadOmrCompareDemo(filePath);
        return;
    }
    // Multi-page PDF scan: render ALL pages via sidecar /api/omr/prepare-compare!
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在展开多页原稿用于同屏对照…"), QStringLiteral("Preparing comparison pages…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QPointer<GracefulMelodyController> self(this);
    QString err;
    if (!ensureSidecarRunning(&err)) {
        if (!self) return;
        m_sidecarBusy = false;
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!self) return;
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(filePath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        m_sidecarBusy = false;
        m_sidecarError = trText(QStringLiteral("无法读取原稿文件"), QStringLiteral("Cannot open scan file"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setRawHeader("Content-Disposition", makeFileDisposition(QStringLiteral("file"), filePath));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    QNetworkReply* reply = m_nam->post(QNetworkRequest(QUrl(sidecarBaseUrl() + QStringLiteral("/api/omr/prepare-compare"))), multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        reply->deleteLater();
        m_sidecarBusy = false;
        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarError = trText(QStringLiteral("展开原稿失败"), QStringLiteral("Failed to render comparison pages"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QStringList urls;
        for (const QJsonValue& pv : doc.object().value(QStringLiteral("pages")).toArray()) {
            const QString u = pv.toObject().value(QStringLiteral("url")).toString();
            if (!u.isEmpty()) urls << u;
        }
        if (urls.isEmpty() || urls.size() != doc.object().value("pages").toArray().size()) {
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("原稿页加载不完整，请重试"), QStringLiteral("Incomplete comparison pages. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        m_sidecarBusy = true;
        downloadComparePageUrls(urls);
    });
}

void GracefulMelodyController::toggleTheme()
{
    if (!uiConfiguration()) {
        return;
    }
    const bool nextDark = !uiConfiguration()->isDarkMode();
    uiConfiguration()->setIsDarkMode(nextDark);
    emit appearanceChanged();
    setStatusBanner(nextDark
                        ? (trText(QStringLiteral("已切换至专业暗夜工作台主题"), QStringLiteral("Switched to Dark Studio theme")))
                        : (trText(QStringLiteral("已切换至暖牙古籍浅色主题"), QStringLiteral("Switched to Urtext Light theme"))));
}

void GracefulMelodyController::toggleLanguage()
{
    const bool nextZh = (langCode() != QStringLiteral("zh_CN"));
    setLanguage(nextZh ? QStringLiteral("zh_CN") : QStringLiteral("en"));
}

void GracefulMelodyController::setLanguage(const QString& code)
{
    if (!languagesConfiguration()) {
        return;
    }
    const QString norm = normalizeSupportedLangCode(code);
    languagesConfiguration()->setCurrentLanguageCode(norm);
    emit languageChanged();
    broadcastStateToAllInstances(this);
    QString nativeName = norm;
    for (const QVariant& item : availableLanguages()) {
        const QVariantMap m = item.toMap();
        if (m.value(QStringLiteral("code")).toString() == norm) {
            nativeName = m.value(QStringLiteral("nativeName")).toString();
            break;
        }
    }
    setStatusBanner(trFmt(norm,
                          QStringLiteral("语言已切换为 %1（工作室界面即时生效，原生菜单栏已同步）"),
                          QStringLiteral("Language switched to %1 (studio UI updated live; native menus synced)"),
                          { nativeName }));
}

void GracefulMelodyController::jumpToMeasure(int measureNumber, int staffIndex, bool byPosition)
{
    INotationPtr notation = globalContext() ? globalContext()->currentNotation() : nullptr;
    if (!notation || !notation->elements() || !notation->interaction()) {
        return;
    }
    QElapsedTimer timer;
    timer.start();

    Score* score = notation->elements()->msScore();
    if (!score) return;

    const int index = byPosition ? measureNumber - 1 : int(m_barNumbers.indexOf(measureNumber));
    if (index < 0 || index >= m_measureCount || staffIndex < 0 || size_t(staffIndex) >= score->nstaves()
        || (!byPosition && m_barNumbers.lastIndexOf(measureNumber) != index)) {
        setStatusBanner(trText(QStringLiteral("小节编号不唯一或已更改，请在画布中选择"), QStringLiteral("Ambiguous or missing bar. Select it in the score.")));
        return;
    }
    auto* target = score->firstMeasure();
    for (int i = 0; target && i < index; ++i) target = target->nextMeasure();
    if (!target) return;
    measureNumber = m_barNumbers[index];
    notation->interaction()->clearSelection();
    notation->interaction()->select({ target }, SelectType::SINGLE, staff_idx_t(staffIndex));
    notation->interaction()->showItem(target, staffIndex);
    m_currentMeasure = measureNumber;
    m_currentMeasurePos = index + 1;
    m_currentStaffIndex = staffIndex;
    updateActiveScanHighlight(true);
    emit scoreStateChanged();

    const double ms = timer.nsecsElapsed() / 1e6;
    setStatusBanner(trText(QStringLiteral("已定位至%1"), QStringLiteral("Jumped to %1")).arg(formatBarLabel(measureNumber, false)),
                    ms);
}

void GracefulMelodyController::selectPartStaff(int staffIndex)
{
    INotationPtr notation = globalContext() ? globalContext()->currentNotation() : nullptr;
    if (!notation || !notation->elements() || !notation->interaction()) {
        return;
    }
    Score* score = notation->elements()->msScore();
    if (!score || !score->firstMeasure()) {
        return;
    }
    const int safeStaff = std::clamp(staffIndex, 0, std::max(0, static_cast<int>(score->nstaves()) - 1));
    notation->interaction()->clearSelection();
    notation->interaction()->select({ score->firstMeasure() }, SelectType::SINGLE, static_cast<staff_idx_t>(safeStaff));
    notation->interaction()->showItem(score->firstMeasure(), safeStaff);
}

bool GracefulMelodyController::parseMeasureRange(const QString& rangeText, int totalMeasures, int& outStart1, int& outEnd1) const
{
    if (totalMeasures <= 0) {
        return false;
    }
    QString trimmed = rangeText.trimmed();
    if (trimmed.isEmpty()) {
        outStart1 = 1;
        outEnd1 = totalMeasures;
        return true;
    }
    // Normalize en-dash / em-dash / tilde to ASCII hyphen
    trimmed.replace(QChar(0x2013), QLatin1Char('-'));
    trimmed.replace(QChar(0x2014), QLatin1Char('-'));
    trimmed.replace(QLatin1Char('~'), QLatin1Char('-'));

    auto resolveRehearsalMark = [this, totalMeasures](const QString& label, int& startBar, int& sectionEndBar) {
        int found = 0;
        for (const auto& item : m_rehearsalMarks) {
            const auto mark = item.toMap();
            if (mark.value("label").toString().compare(label.trimmed(), Qt::CaseInsensitive) != 0) continue;
            const int pos = mark.value("position").toInt();
            if (found && found != pos) return false;
            found = pos;
        }
        if (!found) return false;
        startBar = found;
        sectionEndBar = totalMeasures;
        for (const auto& item : m_rehearsalMarks) {
            const int pos = item.toMap().value("position").toInt();
            if (pos > found) {
                sectionEndBar = pos - 1;
                break;
            }
        }
        return true;
    };

    // Numeric input uses printed labels. Rehearsals, selections and editing use physical positions.
    static const QRegularExpression numeric(QStringLiteral(R"(^\d+(?:\s*-\s*\d+)?$)"));
    if (!numeric.match(trimmed).hasMatch()) {
        if (resolveRehearsalMark(trimmed, outStart1, outEnd1)) return true;
        const auto parts = trimmed.split(QLatin1Char('-'));
        int s1 = 0, e1 = 0, s2 = 0, e2 = 0;
        if (parts.size() == 2 && resolveRehearsalMark(parts[0], s1, e1) && resolveRehearsalMark(parts[1], s2, e2)) {
            outStart1 = std::min(s1, s2);
            outEnd1 = std::max(e1, e2);
            return true;
        }
        return false;
    }

    auto position = [this](const QString& text) {
        bool ok = false;
        const int label = text.trimmed().toInt(&ok);
        const int index = int(m_barNumbers.indexOf(label));
        if (!ok || index < 0 || m_barNumbers.lastIndexOf(label) != index) return 0;
        return index + 1;
    };
    const auto numbers = trimmed.split(QLatin1Char('-'));
    const int first = position(numbers.first());
    const int last = position(numbers.last());
    if (!first || !last) return false;
    outStart1 = std::min(first, last);
    outEnd1 = std::max(first, last);
    return true;
}

bool GracefulMelodyController::applyClefConversion(const QString& clefKey, int octaveShift, const QString& measureRange, int staffIndex)
{
    INotationPtr notation = globalContext() ? globalContext()->currentNotation() : nullptr;
    if (!notation || !notation->elements() || !notation->undoStack()) {
        setStatusBanner(trText(QStringLiteral("请先打开一份乐谱"), QStringLiteral("Open a score first")));
        return false;
    }

    Score* score = notation->elements()->msScore();
    if (!score || score->nstaves() == 0 || !score->firstMeasure()) {
        return false;
    }

    const int totalMeasures = static_cast<int>(score->nmeasures());
    int startBar = 1;
    int endBar = totalMeasures;
    if (measureRange.trimmed().isEmpty() && m_selectedStartBar > 0 && m_selectedEndBar >= m_selectedStartBar) {
        startBar = std::clamp(m_selectedStartBar, 1, totalMeasures);
        endBar = std::clamp(m_selectedEndBar, 1, totalMeasures);
    } else if (!parseMeasureRange(measureRange, totalMeasures, startBar, endBar)) {
        setStatusBanner(trText(QStringLiteral("小节范围格式无效（示例：11-14 或排练号 B / B-D，留空=画布框选或全曲）"), QStringLiteral("Invalid measure range (e.g. 11-14 or rehearsal mark B / B-D)")));
        return false;
    }

    QElapsedTimer timer;
    timer.start();

    staff_idx_t startStaff = 0;
    staff_idx_t endStaff = static_cast<staff_idx_t>(score->nstaves() - 1);
    if (staffIndex >= 0) {
        const auto& scoreParts = score->parts();
        if (static_cast<size_t>(staffIndex) < scoreParts.size() && scoreParts[staffIndex] && !scoreParts[staffIndex]->staves().empty()) {
            startStaff = scoreParts[staffIndex]->staves().front()->idx();
            endStaff = scoreParts[staffIndex]->staves().back()->idx();
        } else {
            setStatusBanner(trText(QStringLiteral("声部已变更，请重新选择"), QStringLiteral("Select a valid part")));
            return false;
        }
    } else if (measureRange.trimmed().isEmpty() && m_selectedStartBar > 0) {
        const auto& selection = score->selection();
        if (!selection.isRange() || selection.staffEnd() <= selection.staffStart()
            || selection.staffEnd() > score->nstaves()) {
            refreshScoreState();
            setStatusBanner(trText(QStringLiteral("选区已更改，请重新选择后再操作"), QStringLiteral("Selection changed. Select the passage again.")));
            return false;
        }
        startStaff = selection.staffStart();
        endStaff = selection.staffEnd() - 1;
    }

    const ClefType targetClef = parseClefKey(clefKey);
    if (targetClef == ClefType::INVALID || octaveShift < -3 || octaveShift > 3) return false;

    Measure* startMeasure = nullptr;
    Measure* endMeasure = nullptr;
    int position = 0;
    for (Measure* m = score->firstMeasure(); m; m = m->nextMeasure()) {
        ++position;
        if (position == startBar) startMeasure = m;
        if (position == endBar) {
            endMeasure = m;
            break;
        }
    }
    const int startNumber = m_barNumbers.value(startBar - 1, startBar);
    const int endNumber = m_barNumbers.value(endBar - 1, endBar);
    if (!startMeasure || !endMeasure) {
        setStatusBanner(trText(QStringLiteral("找不到目标小节，请检查编号"), QStringLiteral("Measure not found")));
        return false;
    }

    const QString octTag = (octaveShift == 0)
        ? QString()
        : QStringLiteral(" %1%2oct").arg(octaveShift > 0 ? QStringLiteral("+") : QString()).arg(octaveShift);
    const QString actionLabel = trText(
        QStringLiteral("丝竹转谱号 (%1%2, m.%3-%4)"),
        QStringLiteral("Clef Conversion (%1%2, m.%3-%4)")).arg(clefKey, octTag).arg(startNumber).arg(endNumber);

    auto stack = notation->undoStack();
    stack->prepareChanges(TranslatableString::untranslatable(String::fromQString(actionLabel)));

    // 1. Change clef cleanly across target staves; restore original clef after mid-score range if endBar < totalMeasures!
    Measure* afterEndMeasure = (endBar < totalMeasures && endMeasure) ? endMeasure->nextMeasure() : nullptr;
    for (staff_idx_t sIdx = startStaff; sIdx <= endStaff; ++sIdx) {
        Staff* staff = score->staff(sIdx);
        if (!staff || !staff->isPitchedStaff(startMeasure->tick())) continue;
        const ClefType origClefAfter = afterEndMeasure ? staff->clef(endMeasure->endTick()) : ClefType::INVALID;
        score->undoChangeClef(staff, startMeasure, targetClef);
        if (afterEndMeasure && origClefAfter != ClefType::INVALID && origClefAfter != targetClef) {
            score->undoChangeClef(staff, afterEndMeasure, origClefAfter);
        }
    }

    // 2. If user also requested octave shift (+1 / -1), select exact bar & staff range and transpose by P8 atomically!
    if (octaveShift != 0) {
        score->deselectAll();
        score->select(startMeasure, SelectType::RANGE, startStaff);
        score->select(endMeasure, SelectType::RANGE, endStaff);

        const TransposeDirection dir = (octaveShift > 0) ? TransposeDirection::UP : TransposeDirection::DOWN;
        const int octaves = std::min(3, std::abs(octaveShift));
        for (int i = 0; i < octaves; ++i) {
            if (!Transpose::transpose(score, TransposeMode::BY_INTERVAL, dir, Key::C, 25, false, false, false)) {
                score->deselectAll();
                stack->rollbackChanges();
                setStatusBanner(trText(QStringLiteral("移调超出音域，已撤销整次转换"), QStringLiteral("Out of range. Conversion rolled back.")));
                return false;
            }
        }
        score->deselectAll();
    }

    stack->commitChanges();
    refreshScoreState();
    refreshUndoState();

    const double ms = timer.nsecsElapsed() / 1e6;
    const QString octBanner = (octaveShift == 0)
        ? QString()
        : trText(QStringLiteral("，%1八度"), QStringLiteral(", %1oct")).arg(octaveShift > 0 ? QStringLiteral("+") : QStringLiteral("-"));
    setStatusBanner(trText(
                        QStringLiteral("转谱号完成：%1（第 %2–%3 小节%4）"),
                        QStringLiteral("Clef converted to %1 (m.%2-%3%4)"))
                        .arg(clefKey)
                        .arg(startNumber)
                        .arg(endNumber)
                        .arg(octBanner),
                    ms);
    return true;
}

bool GracefulMelodyController::applyIntervalTranspose(const QString& intervalCode, const QString& measureRange, int staffIndex,
                                                      bool transposeKeys)
{
    INotationPtr notation = globalContext() ? globalContext()->currentNotation() : nullptr;
    if (!notation || !notation->elements() || !notation->undoStack()) {
        setStatusBanner(trText(QStringLiteral("请先打开一份乐谱"), QStringLiteral("Open a score first")));
        return false;
    }

    TransposeDirection dir = TransposeDirection::UP;
    int intervalIdx = 0;
    if (!parseIntervalSpec(intervalCode, dir, intervalIdx)) {
        setStatusBanner(trText(QStringLiteral("无法识别音程：%1（示例：P8、-P8、M2、-m3、P5）"), QStringLiteral("Unknown interval: %1 (e.g. P8, -P8, M2, -m3, P5)")).arg(intervalCode));
        return false;
    }

    Score* score = notation->elements()->msScore();
    if (!score || score->nstaves() == 0 || !score->firstMeasure()) {
        return false;
    }

    const int totalMeasures = static_cast<int>(score->nmeasures());
    int startBar = 1;
    int endBar = totalMeasures;
    if (measureRange.trimmed().isEmpty() && m_selectedStartBar > 0 && m_selectedEndBar >= m_selectedStartBar) {
        startBar = std::clamp(m_selectedStartBar, 1, totalMeasures);
        endBar = std::clamp(m_selectedEndBar, 1, totalMeasures);
    } else if (!parseMeasureRange(measureRange, totalMeasures, startBar, endBar)) {
        setStatusBanner(trText(QStringLiteral("小节范围格式无效（示例：11-14 或排练号 B / B-D，留空=画布框选或全曲）"), QStringLiteral("Invalid measure range")));
        return false;
    }

    QElapsedTimer timer;
    timer.start();

    Measure* startMeasure = nullptr;
    Measure* endMeasure = nullptr;
    int position = 0;
    for (Measure* m = score->firstMeasure(); m; m = m->nextMeasure()) {
        ++position;
        if (position == startBar) startMeasure = m;
        if (position == endBar) {
            endMeasure = m;
            break;
        }
    }
    const int startNumber = m_barNumbers.value(startBar - 1, startBar);
    const int endNumber = m_barNumbers.value(endBar - 1, endBar);
    if (!startMeasure || !endMeasure) {
        setStatusBanner(trText(QStringLiteral("找不到目标小节，请检查编号"), QStringLiteral("Measure not found")));
        return false;
    }

    staff_idx_t startStaff = 0;
    staff_idx_t endStaff = static_cast<staff_idx_t>(score->nstaves() - 1);
    if (staffIndex >= 0) {
        const auto& scoreParts = score->parts();
        if (static_cast<size_t>(staffIndex) < scoreParts.size() && scoreParts[staffIndex] && !scoreParts[staffIndex]->staves().empty()) {
            startStaff = scoreParts[staffIndex]->staves().front()->idx();
            endStaff = scoreParts[staffIndex]->staves().back()->idx();
        } else {
            setStatusBanner(trText(QStringLiteral("声部已变更，请重新选择"), QStringLiteral("Select a valid part")));
            return false;
        }
    } else if (measureRange.trimmed().isEmpty() && m_selectedStartBar > 0) {
        const auto& selection = score->selection();
        if (!selection.isRange() || selection.staffEnd() <= selection.staffStart()
            || selection.staffEnd() > score->nstaves()) {
            refreshScoreState();
            setStatusBanner(trText(QStringLiteral("选区已更改，请重新选择后再操作"), QStringLiteral("Selection changed. Select the passage again.")));
            return false;
        }
        startStaff = selection.staffStart();
        endStaff = selection.staffEnd() - 1;
    }

    score->deselectAll();
    score->select(startMeasure, SelectType::RANGE, startStaff);
    score->select(endMeasure, SelectType::RANGE, endStaff);

    // Honor user's transposeKeys toggle directly (MuseScore already skips keys on octave shifts!)
    const bool applyKeys = transposeKeys;

    const QString actionLabel = trText(QStringLiteral("丝竹音程移调 (%1, m.%2-%3)"), QStringLiteral("Transpose %1 (m.%2-%3)")).arg(intervalCode.trimmed()).arg(startNumber).arg(endNumber);

    auto stack = notation->undoStack();
    stack->prepareChanges(TranslatableString::untranslatable(String::fromQString(actionLabel)));
    const bool ok = Transpose::transpose(score, TransposeMode::BY_INTERVAL, dir, Key::C, intervalIdx,
                                         applyKeys, /*transposeChordNames*/ true, /*useDoubleSharpsFlats*/ false);
    score->deselectAll();
    if (ok) stack->commitChanges();
    else stack->rollbackChanges();

    refreshScoreState();
    refreshUndoState();

    const double ms = timer.nsecsElapsed() / 1e6;
    if (ok) {
        setStatusBanner(trText(QStringLiteral("移调完成：%1（第 %2–%3 小节）"), QStringLiteral("Transposed by %1 (m.%2-%3)")).arg(intervalCode.trimmed()).arg(startNumber).arg(endNumber),
                        ms);
    } else {
        setStatusBanner(trText(QStringLiteral("移调超出允许音域"), QStringLiteral("Transpose out of range")), ms);
    }
    return ok;
}

bool GracefulMelodyController::insertQuickMarking(const QString& marking)
{
    INotationPtr notation = globalContext() ? globalContext()->currentNotation() : nullptr;
    if (!notation || !notation->elements() || !notation->undoStack()) {
        setStatusBanner(trText(QStringLiteral("请先打开一份乐谱"), QStringLiteral("Open a score first")));
        return false;
    }

    Score* score = notation->elements()->msScore();
    if (!score || !score->firstMeasure()) {
        return false;
    }

    QElapsedTimer timer;
    timer.start();

    // Resolve safe non-MMRest Measure + ChordRest Segment
    Measure* targetMeasure = nullptr;
    Segment* selectedSegment = nullptr;
    track_idx_t targetTrack = 0;

    if (notation->interaction() && notation->interaction()->selection()) {
        const auto elems = notation->interaction()->selection()->elements();
        if (!elems.empty() && elems.front()) {
            EngravingItem* sel = elems.front();
            if (sel->staffIdx() != muse::nidx) {
                targetTrack = staff2track(sel->staffIdx());
            }
            targetMeasure = sel->findMeasure();
            if (sel->isNote() || sel->isChord() || sel->isRest()) {
                selectedSegment = score->tick2segment(sel->tick(), true, SegmentType::ChordRest);
            }
        }
    }
    if (!targetMeasure && notation->interaction()) {
        targetMeasure = notation->interaction()->selectedMeasure();
    }
    if (!targetMeasure) {
        targetMeasure = score->firstMeasure();
    }
    // Never attach directly to an MMRest proxy measure — resolve underlying real Measure by tick!
    if (targetMeasure && targetMeasure->isMMRest()) {
        targetMeasure = score->tick2measure(targetMeasure->tick());
    }
    // Prefer first measure with actual notes/rests if bar 1 is part of a multi-measure rest block
    Segment* targetSeg = selectedSegment ? selectedSegment : (targetMeasure ? targetMeasure->first(SegmentType::ChordRest) : nullptr);
    if (!targetSeg) {
        return false;
    }

    const QString text = marking.trimmed();
    if (text.isEmpty()) return false;
    const DynamicType dynType = parseDynamicType(text);
    const QString actionLabel = trText(QStringLiteral("插入记号: %1"), QStringLiteral("Insert marking: %1")).arg(text);

    auto stack = notation->undoStack();
    stack->prepareChanges(TranslatableString::untranslatable(String::fromQString(actionLabel)));

    if (dynType != DynamicType::OTHER) {
        Dynamic* dyn = Factory::createDynamic(targetSeg);
        dyn->setParent(targetSeg);
        dyn->setDynamicType(String::fromQString(text.toLower()));
        dyn->setTrack(targetTrack);
        score->undoAddElement(dyn);
    } else {
        StaffText* st = Factory::createStaffText(targetSeg, TextStyleType::STAFF);
        st->setParent(targetSeg);
        st->setPlainText(String::fromQString(text));
        st->setTrack(targetTrack);
        score->undoAddElement(st);
    }

    stack->commitChanges();
    refreshUndoState();
    refreshScoreState();

    const double ms = timer.nsecsElapsed() / 1e6;
    setStatusBanner(trText(QStringLiteral("已写入记号「%1」"), QStringLiteral("Inserted marking \"%1\"")).arg(text),
                    ms);
    return true;
}

QString GracefulMelodyController::exportCurrentScoreTempXml() const
{
    INotationPtr notation = globalContext() ? globalContext()->currentNotation() : nullptr;
    if (!notation || !writersRegister()) {
        return QString();
    }

    auto writer = writersRegister()->writer("musicxml");
    if (!writer) {
        return QString();
    }

    const QString tempDir = QDir::tempPath() + QStringLiteral("/graceful_melody_live");
    QDir().mkpath(tempDir);
    const QString tempPath = tempDir + QStringLiteral("/live_%1.musicxml").arg(QUuid::createUuid().toString(QUuid::Id128).left(10));

    muse::io::File outFile{ muse::io::path_t(tempPath) };
    if (!outFile.open(muse::io::IODevice::WriteOnly)) {
        return QString();
    }
    const Ret ret = writer->write(notation, outFile);
    outFile.close();
    if (!ret) {
        QFile::remove(tempPath);
        return QString();
    }
    return tempPath;
}

QString GracefulMelodyController::exportMasterScoreTempXml() const
{
    IMasterNotationPtr master = globalContext() ? globalContext()->currentMasterNotation() : nullptr;
    INotationPtr notation = master ? master->notation() : nullptr;
    if (!notation || !writersRegister()) {
        return QString();
    }
    auto writer = writersRegister()->writer("musicxml");
    if (!writer) {
        return QString();
    }
    const QString tempDir = QDir::tempPath() + QStringLiteral("/graceful_melody_live");
    QDir().mkpath(tempDir);
    const QString tempPath = tempDir + QStringLiteral("/master_%1.musicxml").arg(QUuid::createUuid().toString(QUuid::Id128).left(10));
    muse::io::File outFile{ muse::io::path_t(tempPath) };
    if (!outFile.open(muse::io::IODevice::WriteOnly)) {
        return QString();
    }
    const Ret ret = writer->write(notation, outFile);
    outFile.close();
    if (!ret) {
        QFile::remove(tempPath);
        return QString();
    }
    return tempPath;
}

void GracefulMelodyController::runRustTheoryCheck()
{
    if (!m_hasScore) {
        setStatusBanner(trText(QStringLiteral("请先打开一份乐谱"), QStringLiteral("Open a score first")));
        return;
    }

    const QString rustExe = findRustBinary();
    if (rustExe.isEmpty()) {
        m_validationPassed = false;
        m_validationSummary = trText(QStringLiteral("乐理校验组件未就绪"), QStringLiteral("Theory validator unavailable"));
        emit validationChanged();
        return;
    }

    QElapsedTimer totalTimer;
    totalTimer.start();

    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_validationPassed = false;
        m_validationSummary = trText(QStringLiteral("导出内存 MusicXML 失败"), QStringLiteral("Failed to serialize in-memory MusicXML"));
        emit validationChanged();
        return;
    }

    for (auto* peer : activeInstances()) {
        if (peer && (peer->m_rustCheckProc || !peer->m_rustCheckTempXml.isEmpty())) {
            terminateTrackedProcess(peer, peer->m_rustCheckProc, peer->m_rustCheckTempXml);
        }
    }
    m_rustCheckTempXml = xmlPath;

    m_rustValidating = true;
    m_validationPassed = false;
    m_validationSummary.clear();
    m_validationIssues.clear();
    emit validationChanged();
    broadcastStateToAllInstances(this);

    auto* proc = new QProcess(this);
    m_rustCheckProc = proc;
    connect(proc, &QProcess::errorOccurred, this, [this, proc, xmlPath](QProcess::ProcessError err) {
        if (err == QProcess::FailedToStart) {
            const bool isCurrent = (m_rustCheckProc == proc);
            if (isCurrent) m_rustCheckProc = nullptr;
            if (m_rustCheckTempXml == xmlPath) m_rustCheckTempXml.clear();
            proc->deleteLater();
            QFile::remove(xmlPath);
            if (!isCurrent) return;
            m_rustValidating = false;
            m_validationPassed = false;
            m_validationSummary = trText(QStringLiteral("无法启动乐理校验组件"), QStringLiteral("Failed to launch theory validator"));
            emit validationChanged();
            broadcastStateToAllInstances(this);
        }
    });
    connect(proc, &QProcess::finished, this, [this, proc, xmlPath, totalTimer, revision = m_scoreRevision](int exitCode, QProcess::ExitStatus exitStatus) {
        const QByteArray rawOut = proc->readAllStandardOutput();
        const QByteArray rawErr = proc->readAllStandardError();
        const bool isCurrent = (m_rustCheckProc == proc);
        if (isCurrent) m_rustCheckProc = nullptr;
        if (m_rustCheckTempXml == xmlPath) m_rustCheckTempXml.clear();
        proc->deleteLater();
        QFile::remove(xmlPath);

        if (!isCurrent) return;
        if (revision != m_scoreRevision) {
            m_rustValidating = false;
            emit validationChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        m_rustValidating = false;
        m_rustElapsedMs = totalTimer.nsecsElapsed() / 1e6;

        QJsonParseError perr;
        const QJsonDocument doc = QJsonDocument::fromJson(rawOut, &perr);
        if (exitStatus == QProcess::NormalExit && exitCode == 0 && perr.error == QJsonParseError::NoError
            && doc.isObject() && doc.object().value(QStringLiteral("issues")).isArray()
            && doc.object().value(QStringLiteral("ok")).isBool()) {
            const QJsonObject obj = doc.object();
            const QJsonArray issuesArr = obj.value(QStringLiteral("issues")).toArray();
            int errCount = 0;
            int warnCount = 0;
            QVariantList issues;
            for (const QJsonValue& v : issuesArr) {
                const QJsonObject io = v.toObject();
                const QString sev = io.value(QStringLiteral("severity")).toString().toLower();
                if (sev == QStringLiteral("error")) ++errCount;
                else ++warnCount;
                const QString number = io.value("measure").toVariant().toString().trimmed();
                const int part = io.value("part_index").toInt(m_partsList.size() == 1 ? 0 : -1);
                const int staff = m_partsList.value(part).toMap().value("staffIndex", -1).toInt();
                int position = io.value("bar_position").toInt();
                if (!io.contains("bar_position")) {
                    bool numeric = false;
                    const int label = number.toInt(&numeric);
                    if (numeric && m_barNumbers.count(label) == 1)
                        position = int(m_barNumbers.indexOf(label)) + 1;
                }
                QString pName = io.value(QStringLiteral("part_name")).toString();
                if (pName.isEmpty()) {
                    pName = io.value(QStringLiteral("part_id")).toString();
                }
                QVariantMap row;
                row[QStringLiteral("severity")] = sev;
                row[QStringLiteral("code")] = io.value(QStringLiteral("code")).toString();
                row[QStringLiteral("part")] = pName;
                row[QStringLiteral("measure")] = number;
                row[QStringLiteral("position")] = position;
                row[QStringLiteral("staffIndex")] = staff;
                row[QStringLiteral("canLocate")] = position > 0 && position <= m_measureCount && staff >= 0;
                row[QStringLiteral("message")] = io.value(QStringLiteral("message")).toString();
                issues.append(row);
            }
            m_validationErrors = errCount;
            m_validationWarnings = warnCount;
            m_validationPassed = (errCount == 0 && obj.value(QStringLiteral("ok")).toBool());
            m_validationIssues = issues;
            if (obj.contains(QStringLiteral("elapsed_ms"))) {
                m_rustElapsedMs = obj.value(QStringLiteral("elapsed_ms")).toDouble(m_rustElapsedMs);
            }
            m_validationSummary = trText(QStringLiteral("乐理校验：%1 错误 · %2 警告 (%3 ms)"),
                                         QStringLiteral("Theory check: %1 errors · %2 warnings (%3 ms)"))
                                      .arg(errCount)
                                      .arg(warnCount)
                                      .arg(m_rustElapsedMs, 0, 'f', 1);
            setStatusBanner(m_validationSummary, m_rustElapsedMs);
        } else {
            m_validationPassed = false;
            m_validationSummary = QString::fromUtf8(rawErr.isEmpty() ? rawOut : rawErr).trimmed().left(160);
        }
        emit validationChanged();
        broadcastStateToAllInstances(this);
    });

    proc->start(rustExe, { QStringLiteral("validate"), xmlPath });
}

void GracefulMelodyController::openScoreFile(const QString& filePath)
{
    if (filePath.trimmed().isEmpty() || !projectFilesController()) {
        return;
    }
    const QString cleaned = QDir::fromNativeSeparators(filePath.trimmed());
    projectFilesController()->openProject(mu::project::ProjectFile(muse::io::path_t(cleaned)));
    navigateToNotation();
}

void GracefulMelodyController::openDemoScore()
{
    const QString demoPath = findBundledDemoScore();
    if (!demoPath.isEmpty()) {
        openScoreFile(demoPath);
    } else {
        setStatusBanner(trText(QStringLiteral("未找到示例乐谱文件"), QStringLiteral("Bundled demo score not found")));
    }
}

void GracefulMelodyController::navigateToNotation()
{
    if (interactive()) {
        interactive()->open(Uri("musescore://notation"));
    }
}

void GracefulMelodyController::navigateToStudio()
{
    if (interactive()) {
        interactive()->open(Uri("musescore://studio"));
    }
}

QString GracefulMelodyController::pickLocalFile(const QString& title, const QString& filter)
{
    return QFileDialog::getOpenFileName(nullptr, title, QStandardPaths::writableLocation(QStandardPaths::DocumentsLocation), filter);
}

QStringList GracefulMelodyController::pickLocalFiles(const QString& title, const QString& filter)
{
    return QFileDialog::getOpenFileNames(nullptr, title, QStandardPaths::writableLocation(QStandardPaths::DocumentsLocation), filter);
}

QString GracefulMelodyController::pickSaveFile(const QString& title, const QString& defaultName, const QString& filter)
{
    const QString dir = QStandardPaths::writableLocation(QStandardPaths::DocumentsLocation) + QStringLiteral("/") + defaultName;
    return QFileDialog::getSaveFileName(nullptr, title, dir, filter);
}

void GracefulMelodyController::openExternalUrl(const QString& url)
{
    // D9: Strict URL validation rejecting hostless URLs, userinfo spoofing, port 0, and non-HTTPS remote URLs
    const QUrl u(url.trimmed(), QUrl::StrictMode);
    const QString sch = u.scheme().toLower();
    if (!u.isValid() || u.host().isEmpty() || !u.userInfo().isEmpty() || u.port() == 0) return;
    if (sch == QStringLiteral("https")) {
        QDesktopServices::openUrl(u);
        return;
    }
    if (sch == QStringLiteral("http")) {
        const QString h = u.host().toLower();
        if (h == QStringLiteral("localhost") || QHostAddress(h).isLoopback()) {
            QDesktopServices::openUrl(u);
        }
    }
}

void GracefulMelodyController::revealFileInExplorer(const QString& filePath)
{
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) return;
    const QString native = QDir::toNativeSeparators(filePath);
    if (!QFileInfo::exists(native)) return;
#ifdef Q_OS_WIN
    QProcess::startDetached(QStringLiteral("explorer.exe"), { QStringLiteral("/select,"), native });
#elif defined(Q_OS_MAC)
    QProcess::startDetached(QStringLiteral("open"), { QStringLiteral("-R"), native });
#else
    QDesktopServices::openUrl(QUrl::fromLocalFile(QFileInfo(native).absolutePath()));
#endif
}

QString GracefulMelodyController::findBundledRuntimeRoot() const
{
    const QString appDir = QCoreApplication::applicationDirPath();
    QStringList candidates = {
        QDir::cleanPath(appDir + QStringLiteral("/runtime")),
        QDir::cleanPath(appDir + QStringLiteral("/../runtime")),
        QDir::cleanPath(appDir + QStringLiteral("/../Resources/runtime")),
        QDir::cleanPath(appDir + QStringLiteral("/../../runtime")),
    };
    const QString devRoot = qEnvironmentVariable("GRACEFUL_MELODY_DEV_ROOT").trimmed();
    if (!devRoot.isEmpty()) {
        candidates << QDir::cleanPath(devRoot + QStringLiteral("/installer/stage_v2/runtime"));
#ifdef Q_OS_MAC
        candidates << QDir::cleanPath(devRoot + QStringLiteral("/installer/stage_macos/GracefulMelody.app/Contents/Resources/runtime"));
#endif
    }
    for (const QString& c : candidates) {
        if (QDir(c).exists()) {
            return c;
        }
    }
    return QString();
}

QString GracefulMelodyController::findRustBinary() const
{
    const QString rt = findBundledRuntimeRoot();
#ifdef Q_OS_WIN
    const QString rustName = QStringLiteral("symscore_rs.exe");
#else
    const QString rustName = QStringLiteral("symscore_rs");
#endif
    QStringList candidates = {
        rt.isEmpty() ? QString() : rt + QStringLiteral("/rust/") + rustName,
        QCoreApplication::applicationDirPath() + QStringLiteral("/") + rustName,
    };
    const QString devRoot = qEnvironmentVariable("GRACEFUL_MELODY_DEV_ROOT").trimmed();
    if (!devRoot.isEmpty()) {
        candidates << QDir::cleanPath(devRoot + QStringLiteral("/rust_core/target/release/") + rustName);
    }
    for (const QString& p : candidates) {
        if (!p.isEmpty() && QFileInfo::exists(p)) {
            return p;
        }
    }
    return QString();
}

QString GracefulMelodyController::findBundledDemoScore() const
{
    const QString appDir = QCoreApplication::applicationDirPath();
    const QString rt = findBundledRuntimeRoot();
    QStringList candidates = {
        QDir::cleanPath(appDir + QStringLiteral("/assets/demo_canon.mscz")),
        QDir::cleanPath(appDir + QStringLiteral("/../assets/demo_canon.mscz")),
        QDir::cleanPath(appDir + QStringLiteral("/../Resources/assets/demo_canon.mscz")),
        rt.isEmpty() ? QString() : rt + QStringLiteral("/app/assets/demo_canon.mscz"),
        rt.isEmpty() ? QString() : rt + QStringLiteral("/app/assets/demo_canon.musicxml"),
    };
    const QString devRoot = qEnvironmentVariable("GRACEFUL_MELODY_DEV_ROOT").trimmed();
    if (!devRoot.isEmpty()) {
        candidates << QDir::cleanPath(devRoot + QStringLiteral("/assets/demo_canon.mscz"));
    }
    for (const QString& p : candidates) {
        if (!p.isEmpty() && QFileInfo::exists(p)) {
            return p;
        }
    }
    return QString();
}

QString GracefulMelodyController::findTheoryJsonPath() const
{
    const QString appDir = QCoreApplication::applicationDirPath();
    const QString rt = findBundledRuntimeRoot();
    QStringList candidates = {
        rt.isEmpty() ? QString() : rt + QStringLiteral("/app/knowledge/orchestral_theory.json"),
        QDir::cleanPath(appDir + QStringLiteral("/../knowledge/orchestral_theory.json")),
        QDir::cleanPath(appDir + QStringLiteral("/../Resources/runtime/app/knowledge/orchestral_theory.json")),
    };
    const QString devRoot = qEnvironmentVariable("GRACEFUL_MELODY_DEV_ROOT").trimmed();
    if (!devRoot.isEmpty()) {
        candidates << QDir::cleanPath(devRoot + QStringLiteral("/knowledge/orchestral_theory.json"));
    }
    for (const QString& p : candidates) {
        if (!p.isEmpty() && QFileInfo::exists(p)) {
            return p;
        }
    }
    return QString();
}

QString GracefulMelodyController::findI18nCatalogPath() const
{
    const QString appDir = QCoreApplication::applicationDirPath();
    const QString rt = findBundledRuntimeRoot();
    QStringList candidates;
    const QString devRoot = qEnvironmentVariable("GRACEFUL_MELODY_DEV_ROOT").trimmed();
    if (!devRoot.isEmpty()) {
        candidates << QDir::cleanPath(devRoot + QStringLiteral("/knowledge/i18n/ui_strings.json"));
    }
    candidates
        << (rt.isEmpty() ? QString() : rt + QStringLiteral("/app/knowledge/i18n/ui_strings.json"))
        << QDir::cleanPath(appDir + QStringLiteral("/../knowledge/i18n/ui_strings.json"))
        << QDir::cleanPath(appDir + QStringLiteral("/../Resources/runtime/app/knowledge/i18n/ui_strings.json"));
    for (const QString& p : candidates) {
        if (!p.isEmpty() && QFileInfo::exists(p)) {
            return p;
        }
    }
    return QString();
}

QString GracefulMelodyController::userDataRoot() const
{
    const QString qa = qEnvironmentVariable("GRACEFUL_MELODY_SELFTEST_DIR");
    if (!qa.isEmpty()) {
        const QString dir = qa + QStringLiteral("/UserData");
        QDir().mkpath(dir);
        return dir;
    }
    const QString base = QStandardPaths::writableLocation(QStandardPaths::GenericDataLocation)
                         + QStringLiteral("/GracefulMelody/UserData");
    QDir().mkpath(base);
    return base;
}

QString GracefulMelodyController::customSymbolsPath() const
{
    const QString dir = userDataRoot() + QStringLiteral("/custom_symbols");
    QDir().mkpath(dir);
    return dir + QStringLiteral("/custom_symbols.json");
}

QString GracefulMelodyController::recentScoresPath() const
{
    return userDataRoot() + QStringLiteral("/recent_scores.json");
}

QString GracefulMelodyController::userExportsDir() const
{
    const QString base = userDataRoot() + QStringLiteral("/exports");
    QDir().mkpath(base);
    return base;
}

QString GracefulMelodyController::recoveryDir() const
{
    const QString base = userDataRoot() + QStringLiteral("/recovery");
    QDir().mkpath(base);
    return base;
}

QString GracefulMelodyController::crashDumpsDir() const
{
    const QString base = userDataRoot() + QStringLiteral("/crash_dumps");
    QDir().mkpath(base);
    return base;
}

void GracefulMelodyController::scheduleRecoveryAutosave()
{
    if (m_autosaveDebounce && m_scoreModified && m_hasScore) {
        m_autosaveDebounce->start();
    }
}

bool GracefulMelodyController::saveCrashRecoverySnapshotNow()
{
    if (!m_hasScore || !m_scoreModified || !projectFilesController()) {
        m_autosaveDeferred = false;
        return false;
    }
    // Never stall playback or active note-entry on large orchestral scores; defer without timer churn until idle.
    auto curNotation = globalContext() ? globalContext()->currentNotation() : nullptr;
    const bool liveNoteInput = curNotation && curNotation->interaction() && curNotation->interaction()->noteInput()
                               && curNotation->interaction()->noteInput()->isNoteInputMode();
    if (isPlaying() || liveNoteInput) {
        m_autosaveDeferred = true;
        return false;
    }
    m_autosaveDeferred = false;
    const QString dir = recoveryDir();
    const QString staged = dir + QStringLiteral("/autosave_stage_%1.mscz").arg(QUuid::createUuid().toString(QUuid::Id128).left(8));
    const QString target = dir + QStringLiteral("/autosave.mscz");
    const bool ok = projectFilesController()->saveProjectLocally(
        muse::io::path_t(staged), mu::project::SaveMode::SaveCopy, false);
    if (!ok) {
        QFile::remove(staged);
        return false;
    }
    QFile sf(staged);
    const QByteArray raw = sf.open(QIODevice::ReadOnly) ? sf.readAll() : QByteArray();
    sf.close();
    QFile::remove(staged);
    if (raw.size() < 32 || !raw.startsWith("PK")) {
        return false;
    }
    if (!writeAtomic(target, raw)) {
        return false;
    }
    QJsonObject manifest;
    manifest[QStringLiteral("version")] = 1;
    manifest[QStringLiteral("score_title")] = m_scoreTitle.isEmpty() ? QStringLiteral("Untitled") : m_scoreTitle;
    manifest[QStringLiteral("saved_utc")] = QDateTime::currentDateTimeUtc().toString(Qt::ISODate);
    manifest[QStringLiteral("snapshot_file")] = QStringLiteral("autosave.mscz");
    manifest[QStringLiteral("pid")] = static_cast<qint64>(QCoreApplication::applicationPid());
    return writeAtomic(dir + QStringLiteral("/recovery_manifest.json"), QJsonDocument(manifest).toJson(QJsonDocument::Indented));
}

void GracefulMelodyController::clearCrashRecoverySnapshot()
{
    m_autosaveDeferred = false;
    const QString dir = recoveryDir();
    QFile::remove(dir + QStringLiteral("/recovery_manifest.json"));
    QFile::remove(dir + QStringLiteral("/autosave.mscz"));
    if (m_hasCrashRecovery) {
        m_hasCrashRecovery = false;
        m_crashRecoveryTitle.clear();
        m_crashRecoveryTime.clear();
        m_crashRecoveryFile.clear();
        emit crashRecoveryChanged();
        if (m_inited) broadcastStateToAllInstances(this);
    }
}

void GracefulMelodyController::checkPendingCrashRecovery()
{
    const QString dir = recoveryDir();
    const QString manifestPath = dir + QStringLiteral("/recovery_manifest.json");
    QFile mf(manifestPath);
    if (!mf.open(QIODevice::ReadOnly)) {
        return;
    }
    const QJsonDocument doc = QJsonDocument::fromJson(mf.readAll());
    mf.close();
    if (!doc.isObject()) {
        return;
    }
    const QJsonObject obj = doc.object();
    const QString snapName = QFileInfo(obj.value(QStringLiteral("snapshot_file")).toString(QStringLiteral("autosave.mscz"))).fileName();
    const QString snapPath = dir + QStringLiteral("/") + snapName;
    QFile snap(snapPath);
    if (!snap.open(QIODevice::ReadOnly) || snap.read(2) != "PK" || QFileInfo(snapPath).size() < 32) {
        return;
    }
    snap.close();
    m_hasCrashRecovery = true;
    m_crashRecoveryTitle = obj.value(QStringLiteral("score_title")).toString(QStringLiteral("Untitled"));
    m_crashRecoveryTime = obj.value(QStringLiteral("saved_utc")).toString();
    m_crashRecoveryFile = snapPath;
    emit crashRecoveryChanged();
    if (m_inited) broadcastStateToAllInstances(this);
}

bool GracefulMelodyController::restoreCrashRecovery()
{
    if (!m_hasCrashRecovery || m_crashRecoveryFile.isEmpty() || !QFileInfo::exists(m_crashRecoveryFile)) {
        clearCrashRecoverySnapshot();
        return false;
    }
    QFile src(m_crashRecoveryFile);
    const QByteArray bytes = src.open(QIODevice::ReadOnly) ? src.readAll() : QByteArray();
    src.close();
    if (bytes.size() < 32 || !bytes.startsWith("PK")) {
        clearCrashRecoverySnapshot();
        return false;
    }
    const QString stamp = QDateTime::currentDateTime().toString(QStringLiteral("yyyyMMdd_HHmmss"));
    const QString restoredPath = userExportsDir() + QStringLiteral("/recovered_%1.mscz").arg(stamp);
    if (!writeAtomic(restoredPath, bytes)) {
        setStatusBanner(trText(QStringLiteral("恢复副本写入失败，请检查磁盘权限"), QStringLiteral("Failed to write recovered copy")));
        return false;
    }
    clearCrashRecoverySnapshot();
    openScoreFile(restoredPath);
    setStatusBanner(trText(QStringLiteral("已从上次异常退出前自动备份恢复乐谱：%1"), QStringLiteral("Restored unsaved score from crash recovery: %1")).arg(QFileInfo(restoredPath).fileName()));
    return true;
}

void GracefulMelodyController::dismissCrashRecovery()
{
    clearCrashRecoverySnapshot();
    setStatusBanner(trText(QStringLiteral("已忽略上次异常退出备份"), QStringLiteral("Dismissed crash recovery backup")));
}

static bool readRecentList(const QString& path, QJsonArray& entries)
{
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly)) return !file.exists() && !QFileInfo(path).isSymLink();
    const auto doc = QJsonDocument::fromJson(file.readAll());
    if (file.error() != QFileDevice::NoError || !doc.isArray()) return false;
    entries = doc.array();
    for (const auto& v : entries) {
        if (v.toObject().value("path").toString().trimmed().isEmpty()) return false;
    }
    return true;
}

static QVariantList visibleRecentScores(const QJsonArray& entries)
{
    QVariantList rows;
    for (const auto& v : entries) {
        const auto o = v.toObject();
        const auto path = o.value("path").toString();
        if (!QFileInfo(path).isFile()) continue;
        rows.append(QVariantMap {
            { QStringLiteral("name"), o.value("name").toString(QFileInfo(path).fileName()) },
            { QStringLiteral("path"), path }
        });
        if (rows.size() == 10) break;
    }
    return rows;
}

void GracefulMelodyController::loadRecentScores()
{
    QJsonArray entries;
    if (!readRecentList(recentScoresPath(), entries)) {
        setStatusBanner(trText(QStringLiteral("最近记录无法读取，已保留原文件"), QStringLiteral("Cannot read recent scores. Original preserved.")));
        return;
    }
    const auto rows = visibleRecentScores(entries);
    if (rows == m_recentScores) return;
    m_recentScores = rows;
    emit recentScoresChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::trackRecentProject(bool record)
{
    auto project = globalContext() ? globalContext()->currentProject() : nullptr;
    if (!project) return;
    auto onPath = [this, weak = std::weak_ptr<mu::project::INotationProject>(project)]() {
        const auto current = weak.lock();
        if (!current || !globalContext() || current != globalContext()->currentProject()) return;
        const auto path = current->path().toQString();
        // R6-02 + v1.0.0-beta10: Sync BOTH m_attachedProjectPath and m_lastOmrOutputPath inside the single
        // pathChanged() handler so Save-As preserves OMR compare check-location, page sync, and part-tab switches!
        if (static_cast<const void*>(current.get()) == m_attachedProjectPtr && m_attachedProjectPath != path) {
            const bool wasOmrScore = !m_lastOmrOutputPath.isEmpty()
                && !m_attachedProjectPath.isEmpty()
                && QFileInfo(m_attachedProjectPath) == QFileInfo(m_lastOmrOutputPath);
            m_attachedProjectPath = path;
            if (wasOmrScore && !path.isEmpty()) {
                m_lastOmrOutputPath = QFileInfo(path).absoluteFilePath();
                emit sidecarStateChanged();
            }
            broadcastStateToAllInstances(this);
        }
        auto notation = globalContext()->currentNotation();
        if (path.isEmpty() || !QFileInfo(path).isFile() || QFileInfo(path) == QFileInfo(findBundledDemoScore())) return;
        const auto title = notation && notation->project() == current.get() ? notation->workTitle() : QString();
        recordRecentScore(path, title);
    };
    project->pathChanged().onNotify(this, onPath, Asyncable::Mode::SetReplace);
    if (record) onPath();
}

void GracefulMelodyController::recordRecentScore(const QString& filePath, const QString& displayTitle)
{
    const QString cleanPath = QDir::fromNativeSeparators(QFileInfo(filePath).absoluteFilePath());
    if (filePath.trimmed().isEmpty() || !QFileInfo(cleanPath).isFile()) return;
    // Skip internal temp files
    if (cleanPath.contains(QStringLiteral("graceful_melody_live/live_"), Qt::CaseInsensitive)) return;

    QString label = displayTitle.trimmed();
    if (label.isEmpty()) label = QFileInfo(cleanPath).completeBaseName();

    const auto path = recentScoresPath();
    QFile lock(path + QStringLiteral(".lock"));
    QJsonArray saved;
    if (!tryProfileLock(lock) || !readRecentList(path, saved)) {
        setStatusBanner(trText(QStringLiteral("最近记录被占用或无法读取，本次未更新"), QStringLiteral("Recent scores are busy or unreadable. List unchanged.")));
        return;
    }

    // Other application windows can save, rename or clear their own history.
    // Merge with the current disk snapshot, including temporarily offline scores.
    QJsonObject first;
    QJsonArray tail;
    for (const auto& v : saved) {
        const auto entry = v.toObject();
        const auto prior = QDir::fromNativeSeparators(entry.value("path").toString());
        if (prior.compare(cleanPath, Qt::CaseInsensitive) == 0) {
            if (first.isEmpty()) first = entry;
        } else if (tail.size() < 9) {
            tail.append(entry);
        }
    }
    first["name"] = label;
    first["path"] = cleanPath;
    tail.prepend(first);
    if (tail != saved && !writeAtomic(path, QJsonDocument(tail).toJson(QJsonDocument::Indented))) {
        setStatusBanner(trText(QStringLiteral("无法写入最近记录，请检查目录写入权限"), QStringLiteral("Cannot update recent scores. Check folder permissions.")));
        return;
    }
    const auto rows = visibleRecentScores(tail);
    if (rows == m_recentScores) return;
    m_recentScores = rows;
    emit recentScoresChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::clearRecentScores()
{
    const auto path = recentScoresPath();
    QFile lock(path + QStringLiteral(".lock"));
    if (!tryProfileLock(lock) || !writeAtomic(path, QByteArrayLiteral("[]"))) {
        setStatusBanner(trText(QStringLiteral("无法清空最近记录，请检查占用或目录写入权限"), QStringLiteral("Cannot clear recent scores. Check the file and folder permissions.")));
        return;
    }
    m_recentScores.clear();
    emit recentScoresChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::loadCustomSymbols()
{
    QJsonObject root;
    if (!readDictionary(customSymbolsPath(), root)) {
        m_customSymbols.clear();
        emit customSymbolsChanged();
        setStatusBanner(trText(QStringLiteral("无法读取个人词典，原文件已保留"), QStringLiteral("Cannot read custom dictionary. Original preserved.")));
        return;
    }
    QVariantList rows;
    for (const QJsonValue& v : root.value(QStringLiteral("entries")).toArray()) {
        const QJsonObject o = v.toObject();
        QVariantMap m;
        m[QStringLiteral("id")] = o.value(QStringLiteral("id")).toString();
        m[QStringLiteral("rawLabel")] = o.value(QStringLiteral("raw_label")).toString();
        m[QStringLiteral("canonical")] = o.value(QStringLiteral("canonical")).toString();
        m[QStringLiteral("zhMeaning")] = o.value(QStringLiteral("zh_meaning")).toString();
        m[QStringLiteral("originStyle")] = o.value(QStringLiteral("origin_style")).toString();
        rows.append(m);
    }
    m_customSymbols = rows;
    emit customSymbolsChanged();
}

bool GracefulMelodyController::addCustomSymbol(const QString& rawLabel, const QString& canonical, const QString& zhMeaning,
                                               const QString& originStyle)
{
    const QString raw = rawLabel.trimmed();
    const QString can = canonical.trimmed();
    if (raw.isEmpty() || can.isEmpty()) {
        setStatusBanner(trText(QStringLiteral("请填写手写原字与标准规范记号"), QStringLiteral("Enter raw label and canonical marking")));
        return false;
    }
    const auto path = customSymbolsPath();
    QFile lock(path + QStringLiteral(".lock"));
    if (!tryProfileLock(lock)) {
        setStatusBanner(trText(QStringLiteral("个人词典正在保存或不可写，请稍后重试"), QStringLiteral("Dictionary is busy or read-only. Try again.")));
        return false;
    }
    QJsonObject root;
    if (!readDictionary(path, root)) {
        setStatusBanner(trText(QStringLiteral("个人词典无效或不可读，已保留原文件"), QStringLiteral("Invalid or unreadable dictionary. Original preserved.")));
        return false;
    }
    auto entries = root.value(QStringLiteral("entries")).toArray();
    for (const auto& v : entries) {
        const auto entry = v.toObject();
        if (entry.value(QStringLiteral("raw_label")).toString().trimmed().compare(raw, Qt::CaseInsensitive) == 0) {
            const QString prior = entry.value(QStringLiteral("canonical")).toString();
            setStatusBanner(trText(QStringLiteral("「%1」已对应「%2」，未重复录入"), QStringLiteral("Already saved: %1 → %2")).arg(raw, prior));
            return false;
        }
    }
    QJsonObject rec;
    rec[QStringLiteral("id")] = QUuid::createUuid().toString(QUuid::Id128).left(10);
    rec[QStringLiteral("raw_label")] = raw;
    rec[QStringLiteral("canonical")] = can;
    rec[QStringLiteral("zh_meaning")] = zhMeaning.trimmed().isEmpty() ? can : zhMeaning.trimmed();
    rec[QStringLiteral("category")] = QStringLiteral("custom");
    rec[QStringLiteral("origin_style")] = originStyle.trimmed();
    rec[QStringLiteral("notes")] = QString();
    rec[QStringLiteral("created_at")] = QDateTime::currentDateTimeUtc().toString(Qt::ISODate);
    entries.append(rec);

    root[QStringLiteral("entries")] = entries;

    if (!writeAtomic(path, QJsonDocument(root).toJson(QJsonDocument::Indented))) {
        setStatusBanner(trText(QStringLiteral("词典保存失败"), QStringLiteral("Cannot save dictionary")));
        return false;
    }
    loadCustomSymbols();
    broadcastStateToAllInstances(this);
    setStatusBanner(trText(QStringLiteral("已录入个人手写符号：「%1」→「%2」（后续 OMR 自动归一化）"), QStringLiteral("Saved custom symbol: %1 -> %2")).arg(raw, can));
    return true;
}

bool GracefulMelodyController::deleteCustomSymbol(const QString& entryId)
{
    const auto path = customSymbolsPath();
    QFile lock(path + QStringLiteral(".lock"));
    if (!tryProfileLock(lock)) {
        setStatusBanner(trText(QStringLiteral("个人词典正在保存或不可写，请稍后重试"), QStringLiteral("Dictionary is busy or read-only. Try again.")));
        return false;
    }
    QJsonObject root;
    if (!readDictionary(path, root)) {
        setStatusBanner(trText(QStringLiteral("个人词典无效或不可读，已保留原文件"), QStringLiteral("Invalid or unreadable dictionary. Original preserved.")));
        return false;
    }
    const auto entries = root.value(QStringLiteral("entries")).toArray();

    QJsonArray kept;
    bool removed = false;
    for (const QJsonValue& v : entries) {
        if (v.toObject().value(QStringLiteral("id")).toString() == entryId) {
            removed = true;
            continue;
        }
        kept.append(v);
    }
    if (!removed) return false;

    root[QStringLiteral("entries")] = kept;
    if (!writeAtomic(path, QJsonDocument(root).toJson(QJsonDocument::Indented))) {
        setStatusBanner(trText(QStringLiteral("词典保存失败"), QStringLiteral("Cannot save dictionary")));
        return false;
    }
    loadCustomSymbols();
    broadcastStateToAllInstances(this);
    return true;
}

QString GracefulMelodyController::exportDiagnosticsBundle()
{
    QTemporaryDir stage;
    if (!stage.isValid()) return {};
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) stage.setAutoRemove(false);
    const QString stageDir = stage.path();
    const QString stamp = QDateTime::currentDateTime().toString(QStringLiteral("yyyyMMdd_HHmmss_zzz"))
                          + QUuid::createUuid().toString(QUuid::Id128).left(8);
    QJsonObject summary;
    summary[QStringLiteral("app_version")] = appVersion();
    summary[QStringLiteral("timestamp")] = QDateTime::currentDateTime().toString(Qt::ISODate);
    summary[QStringLiteral("os")] = QSysInfo::prettyProductName();
    summary[QStringLiteral("arch")] = QSysInfo::currentCpuArchitecture();
    summary[QStringLiteral("custom_symbols_count")] = m_customSymbols.size();
    summary[QStringLiteral("recent_scores_count")] = m_recentScores.size();

    QJsonArray exts;
    for (const QVariant& v : m_extensionPacks) {
        const QVariantMap m = v.toMap();
        QJsonObject eo;
        eo[QStringLiteral("id")] = m.value(QStringLiteral("id")).toString();
        eo[QStringLiteral("installed")] = m.value(QStringLiteral("installed")).toBool();
        exts.append(eo);
    }
    summary[QStringLiteral("extensions")] = exts;

    // Include privacy-safe crash dump metadata (filenames, sizes, MDMP header check; no raw paths)
    QJsonArray dumpRows;
    const QDir ddir(crashDumpsDir());
    const QFileInfoList dumps = ddir.entryInfoList({ QStringLiteral("*.dmp") }, QDir::Files, QDir::Time);
    for (int i = 0; i < dumps.size() && i < 20; ++i) {
        const QFileInfo& fi = dumps.at(i);
        QFile df(fi.absoluteFilePath());
        const bool mdmp = df.open(QIODevice::ReadOnly) && df.read(4) == "MDMP";
        QJsonObject dobj;
        dobj[QStringLiteral("filename")] = fi.fileName();
        dobj[QStringLiteral("size_bytes")] = fi.size();
        dobj[QStringLiteral("modified_utc")] = fi.lastModified().toUTC().toString(Qt::ISODate);
        dobj[QStringLiteral("has_mdmp_header")] = mdmp;
        dumpRows.append(dobj);
    }
    summary[QStringLiteral("crash_dumps_count")] = dumpRows.size();
    summary[QStringLiteral("crash_dumps")] = dumpRows;

    // Raw logs can contain private score paths. Export only the allowlisted summary.
    if (!writeAtomic(stageDir + QStringLiteral("/diagnostics_summary.json"),
                     QJsonDocument(summary).toJson(QJsonDocument::Indented))) return {};
    const QString outZip = userExportsDir() + QStringLiteral("/GracefulMelody_Diagnostics_%1.zip").arg(stamp);
    QProcess tar;
    tar.setWorkingDirectory(stageDir);
#ifdef Q_OS_WIN
    tar.start(QStringLiteral("tar.exe"), { QStringLiteral("-a"), QStringLiteral("-cf"), QDir::toNativeSeparators(outZip), QStringLiteral(".") });
#else
    tar.start(QStringLiteral("zip"), { QStringLiteral("-qr"), outZip, QStringLiteral(".") });
#endif
    const bool archived = tar.waitForFinished(8000) && tar.exitStatus() == QProcess::NormalExit
                          && tar.exitCode() == 0;
    QFile archive(outZip);
    if (archived && archive.open(QIODevice::ReadOnly) && archive.read(4) == QByteArray("PK\003\004", 4)) {
        archive.close();
        const QString notice = trText(QStringLiteral("✓ 已导出脱敏诊断包（不含私人乐谱）：%1"), QStringLiteral("✓ Exported diagnostics bundle: %1")).arg(QFileInfo(outZip).fileName());
        m_lastDiagnosticsNotice = notice;
        emit diagnosticsNoticeChanged();
        setStatusBanner(notice);
        if (!qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
            revealFileInExplorer(outZip);
        }
        return outZip;
    }
    m_lastDiagnosticsNotice = trText(QStringLiteral("导出诊断日志失败"), QStringLiteral("Diagnostics export failed"));
    emit diagnosticsNoticeChanged();
    broadcastStateToAllInstances(this);
    return QString();
}

void GracefulMelodyController::repairAndOpenXml(const QString& filePath)
{
    if (m_sidecarBusy || filePath.trimmed().isEmpty()) return;
    if (!QFileInfo(filePath).isFile()) {
        setStatusBanner(trText(QStringLiteral("无法读取待修复的 MusicXML 文件"), QStringLiteral("Cannot open MusicXML file")));
        return;
    }
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在对非标/残缺 MusicXML 执行容错修复…"), QStringLiteral("Repairing malformed MusicXML…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QPointer<GracefulMelodyController> self(this);
    QString err;
    if (!ensureSidecarRunning(&err)) {
        if (!self) return;
        m_sidecarBusy = false;
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!self) return;

    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(filePath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        m_sidecarBusy = false;
        m_sidecarError = trText(QStringLiteral("无法读取待修复的 MusicXML 文件"), QStringLiteral("Cannot open MusicXML file"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setRawHeader("Content-Disposition", makeFileDisposition(QStringLiteral("file"), filePath));
    fp.setBodyDevice(f);
    multiPart->append(fp);

    QNetworkReply* reply = m_nam->post(QNetworkRequest(QUrl(sidecarBaseUrl() + QStringLiteral("/api/repair-xml"))), multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        reply->deleteLater();
        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        const QString fname = obj.value(QStringLiteral("filename")).toString(QStringLiteral("repaired.musicxml"));
        const bool partial = obj.value(QStringLiteral("recovered_partial")).toBool();
        const int errors = obj.value(QStringLiteral("validation")).toObject().value(QStringLiteral("error_count")).toInt();
        if (partial) {
            m_sidecarMessage = trText(QStringLiteral("仅恢复可读内容，副本可能缺段。请核对总谱和小节数。"), QStringLiteral("Partial recovery. Check for missing parts and measures."));
        } else if (errors > 0) {
            m_sidecarMessage = trText(QStringLiteral("修复副本仍有 %1 项问题，请对照原谱。"), QStringLiteral("The repaired copy still has %1 validation errors.")).arg(errors);
        } else {
            m_sidecarMessage = trText(QStringLiteral("正在打开 MusicXML 修复副本，原文件未修改。"), QStringLiteral("Opening a repaired copy. The original is unchanged."));
        }
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        downloadSidecarArtifactAndOpen(dlUrl, obj.value(QStringLiteral("job_id")).toString() + QStringLiteral("_") + fname, true);
    });
}

void GracefulMelodyController::loadTheoryDictionary()
{
    const QString path = findTheoryJsonPath();
    if (path.isEmpty()) {
        return;
    }
    QFile f(path);
    if (!f.open(QIODevice::ReadOnly)) {
        return;
    }
    const QJsonDocument doc = QJsonDocument::fromJson(f.readAll());
    if (!doc.isObject()) {
        return;
    }
    const QJsonObject root = doc.object();
    QVariantList rows;

    // Support orchestral_theory.json ("multilingual_markings" with "canonical"/"zh"/"variants") plus legacy layouts
    auto addEntries = [&rows](const QJsonValue& val, const QString& category) {
        if (val.isArray()) {
            for (const QJsonValue& item : val.toArray()) {
                if (item.isObject()) {
                    const QJsonObject o = item.toObject();
                    const QString term = o.value(QStringLiteral("term")).toString(o.value(QStringLiteral("canonical")).toString()).trimmed();
                    if (term.isEmpty()) continue;
                    QString enLabel = o.value(QStringLiteral("en")).toString(o.value(QStringLiteral("meaning_en")).toString()).trimmed();
                    if (enLabel.isEmpty()) {
                        enLabel = o.value(QStringLiteral("semantic_id")).toString(term).replace(QLatin1Char('.'), QStringLiteral(" · ")).replace(QLatin1Char('_'), QLatin1Char(' '));
                    }
                    QStringList al = o.value(QStringLiteral("aliases")).toVariant().toStringList();
                    if (al.isEmpty()) {
                        al = o.value(QStringLiteral("variants")).toVariant().toStringList();
                    }
                    QVariantMap m;
                    m[QStringLiteral("term")] = term;
                    m[QStringLiteral("category")] = o.value(QStringLiteral("category")).toString(category);
                    m[QStringLiteral("zh")] = o.value(QStringLiteral("zh")).toString(o.value(QStringLiteral("meaning_zh")).toString(term));
                    m[QStringLiteral("en")] = enLabel;
                    m[QStringLiteral("aliases")] = al.join(QStringLiteral(" · "));
                    rows.append(m);
                }
            }
        } else if (val.isObject()) {
            const QJsonObject obj = val.toObject();
            for (auto it = obj.begin(); it != obj.end(); ++it) {
                QVariantMap m;
                m[QStringLiteral("term")] = it.key();
                m[QStringLiteral("category")] = category;
                if (it.value().isObject()) {
                    const QJsonObject o = it.value().toObject();
                    m[QStringLiteral("zh")] = o.value(QStringLiteral("zh")).toString(o.value(QStringLiteral("meaning_zh")).toString());
                    m[QStringLiteral("en")] = o.value(QStringLiteral("en")).toString(o.value(QStringLiteral("meaning_en")).toString());
                    QStringList al;
                    for (const QString& k : { QStringLiteral("de"), QStringLiteral("fr"), QStringLiteral("it"), QStringLiteral("ru") }) {
                        if (o.contains(k) && !o.value(k).toString().isEmpty()) {
                            al << QStringLiteral("%1: %2").arg(k.toUpper(), o.value(k).toString());
                        }
                    }
                    m[QStringLiteral("aliases")] = al.join(QStringLiteral(" · "));
                } else {
                    m[QStringLiteral("zh")] = it.value().toString();
                    m[QStringLiteral("en")] = it.value().toString();
                    m[QStringLiteral("aliases")] = QString();
                }
                rows.append(m);
            }
        }
    };

    if (root.contains(QStringLiteral("multilingual_markings"))) addEntries(root.value(QStringLiteral("multilingual_markings")), QStringLiteral("Orchestral"));
    if (root.contains(QStringLiteral("markings"))) addEntries(root.value(QStringLiteral("markings")), QStringLiteral("Markings"));
    if (root.contains(QStringLiteral("bowing_techniques"))) addEntries(root.value(QStringLiteral("bowing_techniques")), QStringLiteral("Strings / Bowing"));
    if (root.contains(QStringLiteral("multilingual_terms"))) addEntries(root.value(QStringLiteral("multilingual_terms")), QStringLiteral("Multilingual"));
    if (root.contains(QStringLiteral("dynamics"))) addEntries(root.value(QStringLiteral("dynamics")), QStringLiteral("Dynamics"));
    if (root.contains(QStringLiteral("tempo_terms"))) addEntries(root.value(QStringLiteral("tempo_terms")), QStringLiteral("Tempo"));

    // Always include essential orchestral string markings if JSON structure differs
    if (rows.isEmpty()) {
        struct Entry { const char* term; const char* cat; const char* zh; const char* en; const char* aliases; };
        static const Entry defaults[] = {
            { "pizz.", "Strings", "拨弦演奏", "Plucked string", "DE: gezupft · FR: pincé" },
            { "arco", "Strings", "恢复拉弓", "Resume bowing", "DE: gestrichen · FR: avec l'archet" },
            { "div.", "Ensemble", "分声部演奏", "Divided parts", "DE: geteilt · FR: divisé" },
            { "unis.", "Ensemble", "恢复齐奏", "Unison", "DE: zusammen · FR: à l'unisson" },
            { "con sord.", "Strings", "加弱音器", "With mute", "DE: mit Dämpfer · FR: avec sourdine" },
            { "senza sord.", "Strings", "卸弱音器", "Remove mute", "DE: ohne Dämpfer · FR: sans sourdine" },
            { "sul pont.", "Strings", "靠近琴码拉奏", "Near the bridge", "DE: am Steg · FR: sur le chevalet" },
            { "sul tasto", "Strings", "指板上方拉奏", "Over the fingerboard", "DE: am Griffbrett · FR: sur la touche" },
            { "col legno", "Strings", "以弓背敲击或擦弦", "With wood of bow", "DE: mit dem Bogenholz" },
            { "spiccato", "Bowing", "跳弓", "Bouncing bow", "FR: sautillé" },
            { "martelé", "Bowing", "顿弓（锤击起音）", "Hammered detached stroke", "DE: gehämmert" },
            { "rit.", "Tempo", "渐慢", "Gradually slowing down", "DE: zurückhaltend · FR: cédez" },
            { "a tempo", "Tempo", "恢复原速", "Return to original tempo", "DE: im Zeitmaß · FR: au mouvement" },
            { "tacet", "Ensemble", "本乐章休止", "Silent for movement", "DE: schweigt" },
        };
        for (const auto& d : defaults) {
            QVariantMap m;
            m[QStringLiteral("term")] = QString::fromUtf8(d.term);
            m[QStringLiteral("category")] = QString::fromUtf8(d.cat);
            m[QStringLiteral("zh")] = QString::fromUtf8(d.zh);
            m[QStringLiteral("en")] = QString::fromUtf8(d.en);
            m[QStringLiteral("aliases")] = QString::fromUtf8(d.aliases);
            rows.append(m);
        }
    }

    m_theoryTerms = rows;
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);
}

QString GracefulMelodyController::sidecarBaseUrl() const
{
    return QStringLiteral("http://127.0.0.1:%1").arg(sharedSidecar().port);
}

void GracefulMelodyController::stopSharedSidecar()
{
    auto& ss = sharedSidecar();
    if (ss.proc) {
        if (ss.proc->state() != QProcess::NotRunning) {
            ss.proc->closeWriteChannel();
            if (!ss.proc->waitForFinished(1800)) {
                ss.proc->terminate();
                if (!ss.proc->waitForFinished(800)) {
                    ss.proc->kill();
                    ss.proc->waitForFinished(400);
                }
            }
        }
        ss.proc->deleteLater();
        ss.proc.clear();
    }
}

bool GracefulMelodyController::ensureSidecarRunning(QString* outError)
{
    auto& ss = sharedSidecar();
    QPointer<GracefulMelodyController> self(this);
    if (m_downloadingExtension) {
        if (outError) *outError = trText(QStringLiteral("请等待扩展包安装完成"), QStringLiteral("Wait for extension installation"));
        return false;
    }
    if (!ss.quitHookInstalled && qApp) {
        ss.quitHookInstalled = true;
        QObject::connect(qApp, &QCoreApplication::aboutToQuit, []() {
            GracefulMelodyController::stopSharedSidecar();
        });
    }

    // D3-1: Guard nested QEventLoop against controller/reply destruction (prevents UAF and shutdown hangs)
    auto verifyOurHealth = [self](int port) -> bool {
        if (!self || !self->m_nam) return false;
        QNetworkRequest req{ QUrl(QStringLiteral("http://127.0.0.1:%1/api/health").arg(port)) };
        req.setTransferTimeout(600);
        QPointer<QNetworkReply> rep = self->m_nam->get(req);
        if (!rep) return false;
        QEventLoop loop;
        QObject::connect(rep.data(), &QNetworkReply::finished, &loop, &QEventLoop::quit);
        QObject::connect(rep.data(), &QObject::destroyed, &loop, &QEventLoop::quit);
        QObject::connect(self.data(), &QObject::destroyed, &loop, &QEventLoop::quit);
        loop.exec();
        if (!self || !rep) return false;
        const auto health = rep->isReadable() ? QJsonDocument::fromJson(rep->readAll()).object() : QJsonObject();
        const auto process = sharedSidecar().proc;
        const auto session = sharedSidecar().session;
        const bool ok = process && process->processId() > 0 && !session.isEmpty()
                        && health.value(QStringLiteral("desktop_session")).toString() == session
                        && health.value(QStringLiteral("pid")).toInteger() > 0
                        && (rep->error() == QNetworkReply::NoError)
                        && health.value(QStringLiteral("ok")).toBool();
        rep->deleteLater();
        return ok;
    };

    auto sleepMsGuarded = [self](int ms) -> bool {
        if (!self) return false;
        QEventLoop loop;
        QObject::connect(self.data(), &QObject::destroyed, &loop, &QEventLoop::quit);
        QTimer::singleShot(ms, &loop, &QEventLoop::quit);
        loop.exec();
        return !self.isNull();
    };

    auto isPortOccupied = [](int port) -> bool {
        QTcpSocket sock;
        sock.connectToHost(QStringLiteral("127.0.0.1"), static_cast<quint16>(port));
        if (sock.waitForConnected(180)) {
            sock.disconnectFromHost();
            return true;
        }
        return false;
    };

    if (ss.proc && ss.proc->state() != QProcess::NotRunning) {
        QElapsedTimer busyTimer;
        busyTimer.start();
        while (busyTimer.elapsed() < 3000) {
            if (verifyOurHealth(ss.port)) return true;
            if (!self) return false;
            if (!ss.proc || ss.proc->state() == QProcess::NotRunning) break;
            if (!sleepMsGuarded(150)) return false;
        }
        if (!self) return false;
        if (ss.proc && ss.proc->state() != QProcess::NotRunning) {
            if (outError) *outError = trText(QStringLiteral("本地引擎忙，请稍后重试"), QStringLiteral("Local engine is busy. Retry shortly."));
            return false;
        }
    }
    if (isPortOccupied(ss.port)) {
        QTcpServer probe;
        if (!probe.listen(QHostAddress::LocalHost, 0)) {
            if (outError) *outError = probe.errorString();
            return false;
        }
        ss.port = probe.serverPort();
        probe.close();
    }

    const QString rt = findBundledRuntimeRoot();
    const QString devRoot = qEnvironmentVariable("GRACEFUL_MELODY_DEV_ROOT").trimmed();
    QString pyExe;
    QString appSrc;
    bool usingBundledPy = false;
#ifdef Q_OS_WIN
    const QString devPyRel = QStringLiteral("/.venv/Scripts/python.exe");
    const QString bundledPyRel = QStringLiteral("/python/python.exe");
    const QString audRel = QStringLiteral("/audiveris/Audiveris/Audiveris.exe");
#else
    const QString devPyRel = QStringLiteral("/.venv/bin/python3");
    const QString bundledPyRel = QStringLiteral("/python/bin/python3");
    const QString audRel = QStringLiteral("/audiveris/Audiveris/bin/Audiveris");
#endif
    if (!devRoot.isEmpty() && QFileInfo::exists(devRoot + devPyRel)) {
        // Explicit dev/QA override always prefers the live repo .venv & src over any stale stage_v2 runtime!
        pyExe = devRoot + devPyRel;
        appSrc = devRoot + QStringLiteral("/src");
    } else if (!rt.isEmpty() && QFileInfo::exists(rt + bundledPyRel)) {
        pyExe = rt + bundledPyRel;
        appSrc = rt + QStringLiteral("/app/src");
        usingBundledPy = true;
    }

    if (pyExe.isEmpty()) {
        if (outError) {
            *outError = trText(QStringLiteral("本地谱务服务组件未就绪"), QStringLiteral("Local score service unavailable"));
        }
        return false;
    }

    if (!ss.proc) {
        ss.proc = new QProcess(qApp);
    }
    if (ss.proc->state() == QProcess::NotRunning) {
        QProcessEnvironment env = QProcessEnvironment::systemEnvironment();
        env.insert(QStringLiteral("PYTHONUTF8"), QStringLiteral("1"));
        env.insert(QStringLiteral("PYTHONPATH"), appSrc);
        if (usingBundledPy && !rt.isEmpty()) {
            env.insert(QStringLiteral("PYTHONHOME"), rt + QStringLiteral("/python"));
#ifdef Q_OS_WIN
            env.insert(QStringLiteral("PATH"), rt + QStringLiteral("/python;") + rt + QStringLiteral("/python/DLLs;") + env.value(QStringLiteral("PATH")));
#else
            env.insert(QStringLiteral("PATH"), rt + QStringLiteral("/python/bin:") + env.value(QStringLiteral("PATH")));
#endif
            const QString audExe = rt + audRel;
            if (QFileInfo::exists(audExe)) {
                env.insert(QStringLiteral("AUDIVERIS_EXE"), audExe);
            }
        }
        const QString userData = userDataRoot();
        QDir().mkpath(userData);
        env.insert(QStringLiteral("SYMSCORE_DATA_DIR"), userData);
        env.insert(QStringLiteral("MUSESCORE_EXE"), QCoreApplication::applicationFilePath());
        // Wire Extension Center downloaded Audiveris (prefer user extension over bundled runtime) & Tier 3 GGUF!
        const QString extAud = userData + QStringLiteral("/extensions") + audRel;
        const QString bundledAud = rt.isEmpty() ? QString() : (rt + audRel);
        if (QFileInfo::exists(extAud)) {
            env.insert(QStringLiteral("AUDIVERIS_EXE"), extAud);
        } else if (!bundledAud.isEmpty() && QFileInfo::exists(bundledAud)) {
            env.insert(QStringLiteral("AUDIVERIS_EXE"), bundledAud);
        } else {
            env.remove(QStringLiteral("AUDIVERIS_EXE"));
        }
        const QString extGguf = userData + QStringLiteral("/models/handwritten_omr_gguf");
        if (QDir(extGguf).exists()) {
            env.insert(QStringLiteral("SYMSCORE_HANDWRITTEN_GGUF_DIR"), extGguf);
        } else {
            env.remove(QStringLiteral("SYMSCORE_HANDWRITTEN_GGUF_DIR"));
        }
        env.remove(QStringLiteral("GRACEFUL_MELODY_SELFTEST_DIR"));
        ss.session = QUuid::createUuid().toString(QUuid::Id128);
        env.insert(QStringLiteral("GM_DESKTOP_SESSION"), ss.session);
        ss.proc->setProcessEnvironment(env);

        ss.proc->start(pyExe, {
            QStringLiteral("-m"), QStringLiteral("symscore.web.desktop"),
            QStringLiteral("--port"), QString::number(ss.port)
        });
    }

    // Wait up to 12 seconds for uvicorn health endpoint (fail fast if process crashes early!)
    QElapsedTimer waitTimer;
    waitTimer.start();
    while (waitTimer.elapsed() < 12000) {
        if (verifyOurHealth(ss.port)) {
            return true;
        }
        if (!self) return false;
        if (ss.proc && ss.proc->state() == QProcess::NotRunning && waitTimer.elapsed() > 400) {
            const QString stderrTail = QString::fromUtf8(ss.proc->readAllStandardError()).trimmed().right(240);
            if (outError) {
                *outError = trText(QStringLiteral("本地 OMR 引擎异常退出：%1"), QStringLiteral("Local OMR engine exited: %1"))
                                .arg(stderrTail.isEmpty() ? trText(QStringLiteral("启动失败"), QStringLiteral("startup failed")) : stderrTail);
            }
            return false;
        }
        if (!sleepMsGuarded(150)) return false;
    }

    if (outError) {
        *outError = trText(QStringLiteral("本地 OMR 引擎启动超时"), QStringLiteral("Local OMR engine startup timeout"));
    }
    return false;
}

void GracefulMelodyController::downloadSidecarArtifactAndOpen(
    const QString& relUrl, const QString& saveName, bool openInCanvas, int expectedRevision,
    bool applyInPlace, const QString& inPlaceLabel)
{
    auto failed = [this, openInCanvas](const QString& detail) {
        if (openInCanvas) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
        }
        m_sidecarError = detail;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
    };
    if (!relUrl.startsWith(QStringLiteral("/api/jobs/"))) {
        failed(trText(QStringLiteral("未收到有效的文件地址"), QStringLiteral("Missing result URL.")));
        return;
    }
    if (openInCanvas) {
        m_sidecarBusy = true;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
    }
    QNetworkRequest request{QUrl(sidecarBaseUrl() + relUrl)};
    request.setTransferTimeout(30000);
    QNetworkReply* reply = m_nam->get(request);
    connect(reply, &QNetworkReply::finished, this, [this, reply, saveName, openInCanvas, expectedRevision, applyInPlace, inPlaceLabel, failed, generation = m_jianpuGeneration]() {
        reply->deleteLater();
        if (!openInCanvas && generation != m_jianpuGeneration) return;
        if (openInCanvas && expectedRevision >= 0 && expectedRevision != m_scoreRevision) {
            failed(trText(QStringLiteral("下载期间乐谱已更改，请重试"), QStringLiteral("Score changed during download. Retry.")));
            return;
        }
        const QByteArray bytes = reply->readAll();
        if (reply->error() != QNetworkReply::NoError
            || reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt() != 200) {
            failed(trText(QStringLiteral("下载本地产物失败：%1"), QStringLiteral("Failed to download result: %1")).arg(reply->errorString()));
            return;
        }
        if (openInCanvas ? !readableScoreXml(bytes) : QImage::fromData(bytes, "PNG").isNull()) {
            failed(trText(QStringLiteral("返回的乐谱或预览不完整，请重新生成"), QStringLiteral("Incomplete score or preview. Generate it again.")));
            return;
        }
        if (openInCanvas && applyInPlace && m_hasScore) {
            const QString lbl = inPlaceLabel.trimmed().isEmpty()
                ? (trText(QStringLiteral("谱务处理"), QStringLiteral("Score Action")))
                : inPlaceLabel.trimmed();
            m_sidecarMessage = trText(QStringLiteral("正在原位重载画布：%1…"), QStringLiteral("Reloading canvas in-place: %1…")).arg(lbl);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        const QVariantMap postAudit = m_pendingConsistencyAudit;
        const QVariantMap postReadiness = m_pendingReadinessReport;
        const QVariantMap postHygiene = m_pendingHygieneReport;
        const QVariantMap postBow = m_pendingBowingTemplateReport;
        const QVariantMap postBowAudit = m_pendingBowingAuditReport;
        const QVariantMap postEnharm = m_pendingEnharmonicReport;
        const QVariantMap postPlay = m_pendingPlayabilityReport;
        const QVariantMap postBackprop = m_pendingBackpropReport;
        const QVariantMap postDoubling = m_pendingDoublingMuteReport;
        const QVariantMap postErrataFix = m_pendingErrataFixReport;
        const QVariantMap postMultirest = m_pendingMultirestReport;
        const bool postClearUncertain = m_pendingClearUncertainChecks;
        const QVariantMap postClearSingleUncertain = m_pendingClearSingleUncertainCheck;
        clearPendingReports();
        QVariantList keptChecks = m_scanChecks;
        QList<QPair<int, QVariant>> removedDelta;
        const bool mutatesChecks = postClearUncertain || !postClearSingleUncertain.isEmpty();
        if (postClearUncertain) {
            keptChecks.clear();
            for (int idx = 0; idx < m_scanChecks.size(); ++idx) {
                const QVariant& cv = m_scanChecks[idx];
                if (cv.toMap().value(QStringLiteral("kind")).toString() == QStringLiteral("uncertain")) {
                    removedDelta.append({ idx, cv });
                } else {
                    keptChecks.append(cv);
                }
            }
        } else if (!postClearSingleUncertain.isEmpty()) {
            keptChecks.clear();
            bool removedOne = false;
            for (int idx = 0; idx < m_scanChecks.size(); ++idx) {
                const QVariant& cv = m_scanChecks[idx];
                if (!removedOne && sameScanCheckItem(cv.toMap(), postClearSingleUncertain)) {
                    removedOne = true;
                    removedDelta.append({ idx, cv });
                    continue;
                }
                keptChecks.append(cv);
            }
        }
        const bool applied = applyMusicXmlBytesInPlace(
            bytes, lbl, true, -1, -1,
            removedDelta, mutatesChecks && !removedDelta.isEmpty(),
            mutatesChecks ? sharedScanSessionToken() : 0);
        m_sidecarBusy = false;
        if (applied) {
            if (mutatesChecks) {
                m_scanChecks = keptChecks;
                m_readinessReport.clear();
                updateActiveScanHighlight(false);
            }
            if (!postAudit.isEmpty()) {
                m_consistencyAudit = postAudit;
            }
            if (!postReadiness.isEmpty()) {
                m_readinessReport = postReadiness;
            }
            if (!postHygiene.isEmpty()) {
                m_hygieneReport = postHygiene;
            }
            if (!postBow.isEmpty()) {
                m_bowingTemplateReport = postBow;
            }
            if (!postBowAudit.isEmpty()) {
                m_bowingAuditReport = postBowAudit;
            }
            if (!postEnharm.isEmpty()) {
                m_enharmonicReport = postEnharm;
            }
            if (!postPlay.isEmpty()) {
                m_playabilityReport = postPlay;
            }
            if (!postBackprop.isEmpty()) {
                m_backpropReport = postBackprop;
            }
            if (!postDoubling.isEmpty()) {
                m_doublingMuteReport = postDoubling;
            }
            if (!postErrataFix.isEmpty()) {
                m_errataFixReport = postErrataFix;
            }
            if (!postMultirest.isEmpty()) {
                m_multirestReport = postMultirest;
            }
            m_sidecarError.clear();
            m_sidecarMessage = trText(QStringLiteral("已原位更新当前画布：%1（支持 Ctrl+Z 一步撤销）"), QStringLiteral("Updated score in-place: %1 (Ctrl+Z to undo)")).arg(lbl);
            setStatusBanner(m_sidecarMessage);
        } else {
            m_sidecarError = trText(QStringLiteral("原位重载画布失败，请改用另存为新演出稿"), QStringLiteral("In-place score reload failed. Try Save-as-Copy mode."));
        }
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QString safeName = QFileInfo(saveName).fileName();
        safeName.replace(QRegularExpression(QStringLiteral("[\\\\/:*?\"<>|]")), QStringLiteral("_"));
        if (safeName.isEmpty()) safeName = QStringLiteral("artifact.musicxml");
        const QString outPath = userExportsDir() + QStringLiteral("/") + safeName;
        if (QFileInfo::exists(outPath) || !writeAtomic(outPath, bytes)) {
            failed(trText(QStringLiteral("文件已存在或无法写入，请检查导出目录"), QStringLiteral("File exists or is not writable. Check export folder.")));
            return;
        }
        if (openInCanvas) {
            const QString copyReviewId = m_pendingCopyReviewJobId;
            const QVariantMap copyReviewMap = m_pendingCopyReviewManifest;
            m_sidecarBusy = false;
            clearPendingReports();
            if (!copyReviewId.isEmpty() && !copyReviewMap.isEmpty()) {
                const QString revDir = userDataRoot() + QStringLiteral("/workspace_runs/") + copyReviewId;
                QVariantMap payload = copyReviewMap;
                payload.insert(QStringLiteral("score"), safeName);
                const QByteArray revBytes = QJsonDocument(QJsonObject::fromVariantMap(payload)).toJson(QJsonDocument::Compact);
                if (!QDir().mkpath(revDir) || !writeAtomic(revDir + QStringLiteral("/review.json"), revBytes)) {
                    QFile::remove(outPath);
                    failed(trText(QStringLiteral("无法保存复核上下文清单，已中止打开副本"), QStringLiteral("Failed to write review manifest; aborted opening copy.")));
                    return;
                }
            }
            m_sidecarError.clear();
            const QString doneMsg = trText(QStringLiteral("已生成并打开新乐谱：%1"), QStringLiteral("Generated and opened score: %1")).arg(safeName);
            m_sidecarMessage = doneMsg;
            setStatusBanner(doneMsg);
            if (safeName.startsWith("omr_")) m_lastOmrOutputPath = outPath;
            if (safeName.startsWith("merged_")) m_lastMergeOutputPath = outPath;
        } else {
            m_jianpuPreviewPath = QUrl::fromLocalFile(outPath).toString();
        }
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        if (openInCanvas) openScoreFile(outPath);
    });
}

void GracefulMelodyController::downloadComparePageUrls(const QStringList& relUrls)
{
    if (relUrls.isEmpty()) return;
    m_omrPageStarts.clear();
    m_scanChecks.clear();
    bumpScanSessionToken();
    m_omrMeasureConfidence.clear();
    m_omrMeasureBboxes.clear();
    m_activeScanHighlight.clear();
    m_omrOverallConfidence = -1.0;
    m_omrOriginalMeasureCount = 0;
    m_lastOmrSummary.clear();
    m_omrComparePages.clear();
    m_omrComparePageIndex = 0;
    emit scoreStateChanged();
    const QString batchTag = QUuid::createUuid().toString(QUuid::Id128);
    m_compareBatch = batchTag;

    struct CompareDlState {
        QStringList results;
        int remaining = 0;
    };
    auto state = std::make_shared<CompareDlState>();
    state->results.fill(QString(), relUrls.size());
    state->remaining = relUrls.size();

    for (int i = 0; i < relUrls.size(); ++i) {
        const QString rel = relUrls[i];
        const QUrl u(rel.startsWith(QStringLiteral("http")) ? rel : (sidecarBaseUrl() + rel));
        QNetworkReply* imgReply = m_nam->get(QNetworkRequest(u));
        connect(imgReply, &QNetworkReply::finished, this, [this, imgReply, i, batchTag, state]() {
            const QByteArray bytes = imgReply->readAll();
            const auto ierr = imgReply->error();
            imgReply->deleteLater();
            if (batchTag != m_compareBatch) return;
            if (ierr == QNetworkReply::NoError && !QImage::fromData(bytes, "PNG").isNull()) {
                const QString imgPath = userExportsDir() + QStringLiteral("/omr_scan_%1_p%2.png").arg(batchTag).arg(i + 1);
                if (writeAtomic(imgPath, bytes)) {
                    state->results[i] = QUrl::fromLocalFile(imgPath).toString();
                }
            }
            state->remaining--;
            if (state->remaining <= 0) {
                QVariantList validPages;
                for (const QString& p : state->results) {
                    if (!p.isEmpty()) validPages.append(p);
                }
                m_sidecarBusy = false;
                m_compareBatch.clear();
                m_sidecarMessage.clear();
                if (validPages.size() != state->results.size()) {
                    m_sidecarError = trText(QStringLiteral("原稿页加载不完整，请重试"), QStringLiteral("Incomplete comparison pages. Retry."));
                    emit sidecarStateChanged();
                    broadcastStateToAllInstances(this);
                } else if (!validPages.isEmpty()) {
                    m_sidecarMessage = trText(QStringLiteral("已加载 %1 页原稿（可在对照栏顶部翻页，Ctrl+滚轮缩放）"), QStringLiteral("Loaded %1 scan pages for side-by-side compare")).arg(validPages.size());
                    m_omrComparePages = validPages;
                    m_omrComparePageIndex = 0;
                    m_omrPreviewImagePath = validPages.first().toString();
                    m_showOmrCompare = true;
                    emit sidecarStateChanged();
                    broadcastStateToAllInstances(this);
                    emit shellStateChanged();
                    broadcastStateToAllInstances(this);
                }
            }
        });
    }
}

void GracefulMelodyController::runOmrScan(const QString& inputFilePath, const QString& engine, const QString& pages,
                                          bool cleanPencil, bool forceSinglePart)
{
    if (m_sidecarBusy) return;
    if (inputFilePath.trimmed().isEmpty() || !QFileInfo::exists(inputFilePath)) {
        m_sidecarError = trText(QStringLiteral("请先选择 PDF 或乐谱图片"), QStringLiteral("Select a PDF or score image first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_lastOmrSummary.clear();
    m_lastOmrOutputPath.clear();
    m_omrMeasureConfidence.clear();
    m_omrMeasureBboxes.clear();
    m_activeScanHighlight.clear();
    m_omrOverallConfidence = -1.0;
    m_omrProgress = 2;
    m_omrActiveJobId.clear();
    m_sidecarError.clear();
    const QString normEngine = engine.trimmed().isEmpty() ? QStringLiteral("auto") : engine.trimmed();
    const bool isProEngine = (normEngine == QStringLiteral("external_provider"));
    m_sidecarMessage = isProEngine
        ? (trText(QStringLiteral("正在唤醒云端识别引擎，首次约需 20–40 秒…"), QStringLiteral("Waking cloud OMR engine (first request takes ~20–40s)…")))
        : (trText(QStringLiteral("正在唤醒离线 OMR 引擎并提交任务…"), QStringLiteral("Starting async offline OMR job…")));
    emit scoreStateChanged();
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QPointer<GracefulMelodyController> self(this);
    QString err;
    if (!ensureSidecarRunning(&err)) {
        if (!self) return;
        m_sidecarBusy = false;
        m_omrProgress = 0;
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!self) return;

    const QUrl endpoint(sidecarBaseUrl() + QStringLiteral("/api/omr/start"));
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* file = new QFile(inputFilePath, multiPart);
    if (!file->open(QIODevice::ReadOnly)) {
        delete multiPart;
        m_sidecarBusy = false;
        m_omrProgress = 0;
        m_sidecarError = trText(QStringLiteral("无法读取所选文件"), QStringLiteral("Cannot open input file"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    QHttpPart filePart;
    filePart.setRawHeader("Content-Disposition", makeFileDisposition(QStringLiteral("file"), inputFilePath));
    filePart.setBodyDevice(file);
    multiPart->append(filePart);

    auto addField = [multiPart](const QString& name, const QString& value) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(name));
        p.setBody(value.toUtf8());
        multiPart->append(p);
    };
    addField(QStringLiteral("pages"), pages.trimmed());
    addField(QStringLiteral("engine"), normEngine);
    addField(QStringLiteral("clean_pencil"), cleanPencil ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("force_single_part"), forceSinglePart ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("enrich_text"), QStringLiteral("true"));

    QNetworkRequest startReq(endpoint);
    startReq.setTransferTimeout(120000);
    QNetworkReply* reply = m_nam->post(startReq, multiPart);
    multiPart->setParent(reply);

    connect(reply, &QNetworkReply::finished, this, [this, reply]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        reply->deleteLater();

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_omrProgress = 0;
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        m_omrActiveJobId = doc.object().value(QStringLiteral("job_id")).toString();
        if (m_omrActiveJobId.isEmpty()) {
            m_sidecarBusy = false;
            m_sidecarError = trText(QStringLiteral("识谱任务创建失败"), QStringLiteral("Missing OMR job"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        m_omrProgress = doc.object().value(QStringLiteral("progress")).toInt(5);
        m_omrPollErrors = 0;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);

        if (!m_omrPollTimer) {
            m_omrPollTimer = new QTimer(this);
            m_omrPollTimer->setInterval(450);
            connect(m_omrPollTimer, &QTimer::timeout, this, &GracefulMelodyController::pollOmrJobStatus);
        }
        m_omrPollTimer->start();
    });
}

void GracefulMelodyController::pollOmrJobStatus()
{
    if (m_omrActiveJobId.isEmpty()) {
        if (m_omrPollTimer) m_omrPollTimer->stop();
        return;
    }
    if (m_omrPollPending) return;
    m_omrPollPending = true;
    const QString jid = m_omrActiveJobId;
    QNetworkRequest pollRequest(QUrl(sidecarBaseUrl() + QStringLiteral("/api/omr/status/") + jid));
    pollRequest.setTransferTimeout(10000);
    QNetworkReply* reply = m_nam->get(pollRequest);
    connect(reply, &QNetworkReply::finished, this, [this, reply, jid]() {
        m_omrPollPending = false;
        reply->deleteLater();
        if (jid != m_omrActiveJobId) return;
        const QByteArray raw = reply->readAll();
        if (reply->error() != QNetworkReply::NoError || !QJsonDocument::fromJson(raw).object().contains(QStringLiteral("state"))) {
            m_omrPollErrors++;
            if (m_omrPollErrors >= 5) {
                if (m_omrPollTimer) m_omrPollTimer->stop();
                m_sidecarBusy = false;
                m_omrProgress = 0;
                m_omrActiveJobId.clear();
                m_sidecarError = trText(QStringLiteral("本地 OMR 引擎连接中断，请重试"), QStringLiteral("Lost connection to local OMR engine"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
            }
            return;
        }
        m_omrPollErrors = 0;
        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (!doc.isObject()) return;

        const QJsonObject st = doc.object();
        const QString state = st.value(QStringLiteral("state")).toString();
        m_omrProgress = st.value(QStringLiteral("progress")).toInt(m_omrProgress);
        const QString msg = st.value(QStringLiteral("message")).toString();
        if (!msg.isEmpty()) m_sidecarMessage = msg;

        if (state == QStringLiteral("done")) {
            if (m_omrPollTimer) m_omrPollTimer->stop();
            m_omrProgress = 100;
            m_omrActiveJobId.clear();

            const QJsonObject obj = st.value(QStringLiteral("result")).toObject();
            const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
            const QString fname = obj.value(QStringLiteral("filename")).toString(QStringLiteral("omr_result.musicxml"));
            const QString outputName = QStringLiteral("omr_") + jid + QStringLiteral("_") + QFileInfo(fname).fileName();
            const auto validation = obj.value(QStringLiteral("validation")).toObject();
            const int errors = validation.value(QStringLiteral("error_count")).toInt(-1);
            const int warnings = validation.value(QStringLiteral("warning_count")).toInt(-1);
            m_lastOmrSummary = trText(QStringLiteral("识谱草稿，须核对原稿。校验错误 %1，警告 %2"), QStringLiteral("OMR draft. Check against original. Errors: %1, warnings: %2")).arg(errors).arg(warnings);
            const auto cross = obj.value(QStringLiteral("cross_check")).toObject();
            const auto manuscript = cross.value(QStringLiteral("manuscript")).toObject();
            const auto printed = cross.value(QStringLiteral("printed")).toObject();
            const auto layout = manuscript.isEmpty() ? printed : manuscript;
            if (cross.contains("audiveris_errors")) {
                if (cross.value("audiveris_errors").isNull() || cross.value("homr_errors").isNull()) {
                    m_lastOmrSummary += trText(QStringLiteral("。仅完成单引擎识别，未交叉校验。"), QStringLiteral(". Single engine only. No cross-check."));
                } else {
                    const auto count = cross.value("disagreed_measures").toArray().size();
                    m_lastOmrSummary += trText(QStringLiteral("。双引擎读数有 %1 处分歧，请复核。"), QStringLiteral(". %1 differences between engines. Review the scan.")).arg(count);
                }
            }
            if (!manuscript.isEmpty()) {
                QStringList ranges;
                int start = 0, last = 0;
                auto appendRange = [&]() {
                    if (start > 0) ranges << (start == last ? QString::number(start) : QStringLiteral("%1–%2").arg(start).arg(last));
                };
                for (const auto& value : manuscript.value(QStringLiteral("review")).toArray()) {
                    const int bar = value.toInt();
                    if (!start || bar != last + 1) {
                        appendRange();
                        start = bar;
                    }
                    last = bar;
                }
                appendRange();
                if (!ranges.isEmpty()) m_lastOmrSummary += (trText(QStringLiteral("。重点校对小节 "), QStringLiteral(". Review bars "))) + ranges.join(QStringLiteral(", "));
                QStringList unpaired;
                for (const auto& bar : manuscript.value(QStringLiteral("slur_review")).toArray()) {
                    unpaired << QString::number(bar.toInt());
                }
                if (!unpaired.isEmpty()) {
                    m_lastOmrSummary += (trText(QStringLiteral("。连线待补录 "), QStringLiteral(". Check slurs in "))) + unpaired.join(QStringLiteral(", "));
                }
                if (manuscript.value(QStringLiteral("meter_inferred")).toBool()) {
                    m_lastOmrSummary += trText(QStringLiteral("。续页拍号为推断值，请复核调号及双音"), QStringLiteral(". Meter inferred. Verify keys and double stops"));
                }
                m_lastOmrSummary += trText(QStringLiteral("。请核对反复、弓指法、力度和速度。"), QStringLiteral(". Check repeats, bowings, fingerings, dynamics and tempo."));
            }
            if (errors != 0 || warnings != 0) m_sidecarError = m_lastOmrSummary;
            m_sidecarMessage = m_lastOmrSummary;

            QJsonArray pageNames;
            for (const auto& page : obj.value(QStringLiteral("pages")).toArray()) {
                pageNames.append(page.toObject().value(QStringLiteral("filename")));
            }
            const auto checks = obj.value(QStringLiteral("review_checks")).toArray();
            const auto measureConfArr = obj.value(QStringLiteral("measure_confidence")).toArray();
            const auto measureBboxArr = obj.value(QStringLiteral("measure_bboxes")).toArray();
            const double overallConf = obj.value(QStringLiteral("confidence")).isDouble()
                ? obj.value(QStringLiteral("confidence")).toDouble(-1.0)
                : -1.0;
            // B4: Fallback bars & pageStarts for external GracefulOMR Pro when cross_check is null
            int reviewBars = layout.value(QStringLiteral("measures")).toInt(0);
            if (reviewBars <= 0) {
                const auto valParts = validation.value(QStringLiteral("parts")).toArray();
                if (!valParts.isEmpty()) {
                    reviewBars = valParts.first().toObject().value(QStringLiteral("measure_count")).toInt(0);
                }
            }
            if (reviewBars <= 0 && !measureConfArr.isEmpty()) {
                int maxBp = 0;
                for (const auto& mv : measureConfArr) {
                    const auto mo = mv.toObject();
                    maxBp = std::max(maxBp, mo.value(QStringLiteral("bar_position")).toInt(0));
                }
                reviewBars = std::max(maxBp, static_cast<int>(measureConfArr.size()));
            }
            QJsonArray reviewPageStarts = layout.value(QStringLiteral("page_starts")).toArray();
            if (reviewPageStarts.isEmpty() && reviewBars > 0) {
                if (pageNames.size() == 1) {
                    reviewPageStarts.append(1);
                } else if (pageNames.size() > 1 && !measureBboxArr.isEmpty()) {
                    // Derive strictly non-overlapping, contiguously covered pageStarts from multi-page measure_bboxes
                    // so both locateScanCheck() and setOmrComparePage() synchronize reliably across pages.
                    QVector<int> minBarByPage(pageNames.size(), std::numeric_limits<int>::max());
                    QVector<int> maxBarByPage(pageNames.size(), 0);
                    QVector<int> pageOfBar(reviewBars + 1, -1);
                    bool bboxConsistent = true;
                    for (const auto& bv : measureBboxArr) {
                        const auto bo = bv.toObject();
                        const int pg = bo.value(QStringLiteral("page")).toInt(-1);
                        const int bp = bo.value(QStringLiteral("bar_position")).toInt(0);
                        if (pg < 0 || pg >= pageNames.size() || bp < 1 || bp > reviewBars) {
                            bboxConsistent = false;
                            break;
                        }
                        if (pageOfBar[bp] != -1 && pageOfBar[bp] != pg) {
                            bboxConsistent = false;
                            break;
                        }
                        pageOfBar[bp] = pg;
                        minBarByPage[pg] = std::min(minBarByPage[pg], bp);
                        maxBarByPage[pg] = std::max(maxBarByPage[pg], bp);
                    }
                    bool validSeq = bboxConsistent && (minBarByPage.value(0) == 1);
                    for (int pi = 1; validSeq && pi < pageNames.size(); ++pi) {
                        if (minBarByPage[pi] == std::numeric_limits<int>::max()
                            || maxBarByPage[pi - 1] >= minBarByPage[pi]
                            || minBarByPage[pi] > reviewBars) {
                            validSeq = false;
                        }
                    }
                    for (int b = 1; validSeq && b <= reviewBars; ++b) {
                        if (pageOfBar[b] < 0) {
                            validSeq = false;
                        }
                    }
                    if (validSeq) {
                        for (int sb : minBarByPage) {
                            reviewPageStarts.append(sb);
                        }
                    }
                }
            }
            const QJsonObject review {
                { QStringLiteral("score"), outputName },
                { QStringLiteral("checks"), checks },
                { QStringLiteral("measureConfidence"), measureConfArr },
                { QStringLiteral("measureBboxes"), measureBboxArr },
                { QStringLiteral("overallConfidence"), overallConf },
                { QStringLiteral("summary"), m_lastOmrSummary },
                { QStringLiteral("pageStarts"), reviewPageStarts },
                { QStringLiteral("bars"), reviewBars },
                { QStringLiteral("pages"), pageNames }
            };
            if (!QRegularExpression(QStringLiteral("^omr_[a-f0-9]{8}$")).match(jid).hasMatch()
                || !writeAtomic(userDataRoot() + QStringLiteral("/workspace_runs/") + jid + QStringLiteral("/review.json"),
                                QJsonDocument(review).toJson())) {
                m_sidecarError = trText(QStringLiteral("无法保存原稿对照信息"), QStringLiteral("Failed to save scan comparison"));
            }
            if (obj.value(QStringLiteral("entitlement")).isObject()) {
                // D4-1: Invalidate stale cross-window refreshes after merging fresh OMR entitlement
                cancelAllOmrRefreshes();
                const QVariantMap ent = obj.value(QStringLiteral("entitlement")).toObject().toVariantMap();
                QVariantMap merged = m_omrProviderStatus;
                for (auto it = ent.constBegin(); it != ent.constEnd(); ++it) {
                    merged[it.key()] = it.value();
                }
                merged[QStringLiteral("configured")] = true;
                merged[QStringLiteral("reachable")] = true;
                merged[QStringLiteral("cached")] = false;
                m_omrProviderStatus = merged;
                saveOmrStatusCache(merged, resolveActiveOmrProvider(false));
                m_externalOmrReady = true;
                emit extensionsStateChanged();
            }
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            downloadSidecarArtifactAndOpen(dlUrl, outputName, true);
        } else if (state == QStringLiteral("error") || state == QStringLiteral("cancelled")) {
            if (m_omrPollTimer) m_omrPollTimer->stop();
            m_sidecarBusy = false;
            m_omrProgress = 0;
            m_omrActiveJobId.clear();
            bool shouldRefreshLicense = false;
            if (state == QStringLiteral("error")) {
                m_sidecarError = st.value(QStringLiteral("error")).toString(msg);
                const QString errCode = st.value(QStringLiteral("error_code")).toString().trimmed();
                static const QSet<QString> licErrs {
                    QStringLiteral("TRIAL_EXHAUSTED"),
                    QStringLiteral("LICENSE_EXPIRED"),
                    QStringLiteral("LICENSE_REVOKED"),
                    QStringLiteral("LICENSE_INVALID"),
                    QStringLiteral("DEVICE_LIMIT_EXCEEDED"),
                };
                shouldRefreshLicense = licErrs.contains(errCode);
            } else {
                m_sidecarMessage = trText(QStringLiteral("已取消识谱任务"), QStringLiteral("OMR scan cancelled"));
            }
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            if (shouldRefreshLicense) {
                QTimer::singleShot(0, this, &GracefulMelodyController::refreshOmrProviderStatus);
            }
        } else {
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        }
    });
}

void GracefulMelodyController::cancelOmrScan()
{
    if (m_omrActiveJobId.isEmpty()) return;
    QNetworkReply* reply = m_nam->post(QNetworkRequest(QUrl(sidecarBaseUrl() + QStringLiteral("/api/omr/cancel/") + m_omrActiveJobId)), QByteArray());
    connect(reply, &QNetworkReply::finished, reply, &QNetworkReply::deleteLater);
    m_sidecarMessage = trText(QStringLiteral("正在取消识谱任务…"), QStringLiteral("Cancelling OMR…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::invalidateSplitOptions()
{
    if (m_sidecarBusy || (m_splitPartItems.isEmpty() && m_splitPartsDir.isEmpty())) return;
    m_splitFromCurrent = false;
    m_splitPartItems.clear();
    m_splitPartsDir.clear();
    m_statusBanner.clear();
    m_lastEditLatencyMs = 0;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("拆谱设置已更改，请重新拆分。原分谱文件已保留。"), QStringLiteral("Split settings changed. Split again. Existing files were kept."));
    emit statusBannerChanged();
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::runSplitScore(const QString& inputFilePath, bool splitDivisi, bool addMultirest,
                                             bool optimizePageTurns, bool addCueNotes, bool duplexPageTurns)
{
    if (!m_sidecarBusy) startSplit(inputFilePath, splitDivisi, addMultirest, optimizePageTurns, addCueNotes, duplexPageTurns, false);
}

void GracefulMelodyController::startSplit(const QString& inputFilePath, bool splitDivisi, bool addMultirest, bool optimizePageTurns,
                                          bool addCueNotes, bool duplexPageTurns, bool currentSnapshot)
{
    const int revision = m_scoreRevision;
    m_splitPartItems.clear();
    m_splitPartsDir.clear();
    m_splitFromCurrent = false;
    if (inputFilePath.trimmed().isEmpty() || !QFileInfo::exists(inputFilePath)) {
        m_sidecarError = trText(QStringLiteral("请先选择总谱文件"), QStringLiteral("Select a full score file first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在拆分交响分谱并合并多小节休止符…"), QStringLiteral("Splitting full score into parts…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QPointer<GracefulMelodyController> self(this);
    QString err;
    if (!ensureSidecarRunning(&err)) {
        if (currentSnapshot) QFile::remove(inputFilePath);
        if (!self) return;
        m_sidecarBusy = false;
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!self) {
        if (currentSnapshot) QFile::remove(inputFilePath);
        return;
    }

    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* file = new QFile(inputFilePath, multiPart);
    if (!file->open(QIODevice::ReadOnly)) {
        delete multiPart;
        if (currentSnapshot) QFile::remove(inputFilePath);
        m_sidecarBusy = false;
        m_sidecarError = trText(QStringLiteral("无法读取总谱文件"), QStringLiteral("Cannot open score file"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart filePart;
    filePart.setRawHeader("Content-Disposition", makeFileDisposition(QStringLiteral("file"), inputFilePath));
    filePart.setBodyDevice(file);
    multiPart->append(filePart);

    auto addField = [multiPart](const QString& name, const QString& value) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(name));
        p.setBody(value.toUtf8());
        multiPart->append(p);
    };
    addField(QStringLiteral("split_divisi"), splitDivisi ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("add_multirest"), addMultirest ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("optimize_page_turns"), optimizePageTurns ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("duplex_page_turns"), duplexPageTurns ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("add_cue_notes"), addCueNotes ? QStringLiteral("true") : QStringLiteral("false"));

    QNetworkRequest splitReq(QUrl(sidecarBaseUrl() + QStringLiteral("/api/split")));
    splitReq.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(splitReq, multiPart);
    multiPart->setParent(reply);

    connect(reply, &QNetworkReply::finished, this, [this, reply, inputFilePath, currentSnapshot, revision]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        reply->deleteLater();
        if (currentSnapshot) {
            QFile::remove(inputFilePath);
        }

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }

        const QJsonObject obj = doc.object();
        const QJsonArray arr = obj.value(QStringLiteral("parts")).toArray();
        const QString outDir = userExportsDir() + QStringLiteral("/split_") + obj.value(QStringLiteral("job_id")).toString();
        QDir().mkpath(outDir);

        if (arr.isEmpty()) {
            m_sidecarBusy = false;
            m_sidecarError = trText(QStringLiteral("未检测到可拆分的独立声部"), QStringLiteral("No parts found to split"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }

        // Wait until ALL part files finish writing locally before showing list (zero race condition & leak-free!)
        struct SplitDlState {
            QVariantList items;
            int remaining = 0;
            int failed = 0;
        };
        auto state = std::make_shared<SplitDlState>();
        state->remaining = arr.size();
        m_sidecarMessage = trText(QStringLiteral("正在保存 %1 份独立分谱到本地…"), QStringLiteral("Saving %1 split parts locally…")).arg(arr.size());
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);

        for (const QJsonValue& v : arr) {
            const QJsonObject po = v.toObject();
            const QString fname = po.value(QStringLiteral("filename")).toString();
            const QString dlUrl = po.value(QStringLiteral("download_url")).toString();
            const QString localPath = outDir + QStringLiteral("/") + fname;

            QVariantMap row;
            row[QStringLiteral("partName")] = po.value(QStringLiteral("part_name")).toString();
            row[QStringLiteral("filename")] = fname;
            row[QStringLiteral("measureCount")] = po.value(QStringLiteral("measure_count")).toInt();
            row[QStringLiteral("multirestGroups")] = po.value(QStringLiteral("multimeasure_rest_groups")).toInt();
            row[QStringLiteral("pageTurnBreaks")] = po.value(QStringLiteral("page_turn_breaks")).toInt();
            row[QStringLiteral("localPath")] = localPath;
            state->items.append(row);

            QNetworkRequest partRequest{QUrl(sidecarBaseUrl() + dlUrl)};
            partRequest.setTransferTimeout(30000);
            QNetworkReply* dl = m_nam->get(partRequest);
            connect(dl, &QNetworkReply::finished, this, [this, dl, localPath, outDir, state, currentSnapshot, revision]() {
                bool writeOk = false;
                if (dl->error() == QNetworkReply::NoError
                    && dl->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt() == 200) {
                    const auto bytes = dl->readAll();
                    writeOk = readableScoreXml(bytes) && !QFileInfo::exists(localPath) && writeAtomic(localPath, bytes);
                }
                if (!writeOk) {
                    state->failed++;
                }
                dl->deleteLater();
                state->remaining--;
                if (state->remaining <= 0) {
                    const bool stale = currentSnapshot && revision != m_scoreRevision;
                    m_sidecarBusy = false;
                    if (stale) {
                        m_sidecarError = trText(QStringLiteral("拆谱期间总谱已更改，请重新拆分"), QStringLiteral("Score changed while splitting. Split again."));
                    } else if (state->failed > 0) {
                        m_sidecarError = trText(QStringLiteral("拆谱部分下载失败（%1/%2 份未写入磁盘）"), QStringLiteral("%1/%2 split parts failed to download")).arg(state->failed).arg(state->items.size());
                    } else {
                        m_splitPartItems = state->items;
                        m_splitPartsDir = outDir;
                        m_splitFromCurrent = currentSnapshot;
                        m_sidecarMessage = trText(QStringLiteral("拆谱完成：共生成 %1 份独立分谱（已落盘，可直接预览或批量导出）"), QStringLiteral("Split complete: %1 orchestral parts ready")).arg(m_splitPartItems.size());
                    }
                    emit sidecarStateChanged();
                    broadcastStateToAllInstances(this);
                }
            });
        }
    });
}

void GracefulMelodyController::runSplitCurrentScore(bool splitDivisi, bool addMultirest, bool optimizePageTurns,
                                                    bool addCueNotes, bool duplexPageTurns)
{
    if (m_sidecarBusy) return;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarError = trText(QStringLiteral("请先在乐谱页打开一份总谱"), QStringLiteral("Open a score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    startSplit(xmlPath, splitDivisi, addMultirest, optimizePageTurns, addCueNotes, duplexPageTurns, true);
}

void GracefulMelodyController::runCueNotesOnCurrent(const QString& action, int minRestBars, int cueBars, bool inPlace,
                                                    bool allowCueClef, bool includeUnpitchedTargets)
{
    if (m_sidecarBusy) return;
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
    const bool isStrip = (action.trimmed().toLower() == QStringLiteral("strip"));
    if (!isStrip && m_partsList.size() < 2) {
        m_sidecarError = trText(QStringLiteral("自动提示音仅适用于多声部交响总谱（至少 2 个声部）"), QStringLiteral("Cue notes require a multi-part score (>= 2 parts)"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    // N01: In-place cue operations replace the active project and push a full-score undo snapshot;
    // block part-excerpt tabs so a single excerpt never overwrites the full orchestral master score!
    auto master = globalContext() ? globalContext()->currentMasterNotation() : nullptr;
    auto curNotation = globalContext() ? globalContext()->currentNotation() : nullptr;
    if (effInPlace && master && curNotation && curNotation != master->notation()) {
        m_sidecarError = trText(QStringLiteral("请先切回「总谱」标签页再执行原位提示音操作（或勾选另存副本导出）"), QStringLiteral("Switch back to the Full Score tab before running in-place cue notes (or enable Save as Copy)"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString xmlPath = effInPlace ? exportMasterScoreTempXml() : exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarError = trText(QStringLiteral("请先打开一份电子总谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    const int revision = m_scoreRevision;
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = isStrip
        ? (trText(QStringLiteral("正在清除当前总谱中的提示音…"), QStringLiteral("Stripping cue notes from score…")))
        : (trText(QStringLiteral("正在分析长休止并自动生成移调提示音 (Cue Notes)…"), QStringLiteral("Generating transposed orchestral cue notes…")));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QPointer<GracefulMelodyController> self(this);
    QString err;
    if (!ensureSidecarRunning(&err)) {
        QFile::remove(xmlPath);
        if (!self) return;
        m_sidecarBusy = false;
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }

    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱数据"), QStringLiteral("Cannot read temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);

    auto addField = [multiPart](const QString& name, const QString& value) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(name));
        p.setBody(value.toUtf8());
        multiPart->append(p);
    };
    addField(QStringLiteral("action"), isStrip ? QStringLiteral("strip") : QStringLiteral("generate"));
    addField(QStringLiteral("min_rest_bars"), QString::number(std::max(2, minRestBars)));
    addField(QStringLiteral("cue_bars"), QString::number(std::max(1, cueBars)));
    addField(QStringLiteral("fit_octave"), QStringLiteral("true"));
    addField(QStringLiteral("allow_cue_clef"), allowCueClef ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("include_unpitched_targets"), includeUnpitchedTargets ? QStringLiteral("true") : QStringLiteral("false"));

    QNetworkRequest cueReq(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/cue-notes")));
    cueReq.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(cueReq, multiPart);
    multiPart->setParent(reply);

    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, isStrip, minRestBars, revision, effInPlace]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarError = trText(QStringLiteral("处理期间总谱已更改，请重试"), QStringLiteral("Score changed while processing. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }

        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        if (isStrip) {
            const int removed = meta.value(QStringLiteral("removed_cue_notes")).toInt(0);
            if (removed <= 0) {
                m_sidecarBusy = false;
                m_sidecarMessage = trText(QStringLiteral("当前总谱未包含提示音"), QStringLiteral("No cue notes found in current score"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            m_sidecarMessage = trText(QStringLiteral("已清除 %1 个提示音，正在更新画布…"), QStringLiteral("Removed %1 cue notes — opening score…")).arg(removed);
        } else {
            const int inserted = meta.value(QStringLiteral("cues_inserted_count")).toInt(0);
            if (inserted <= 0) {
                m_sidecarBusy = false;
                m_sidecarMessage = trText(QStringLiteral("未发现达到 %1 小节以上的长休止重入点，无需插入提示音"), QStringLiteral("No long rest re-entries (>= %1 bars) found")).arg(std::max(2, minRestBars));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            m_sidecarMessage = trText(QStringLiteral("已自动插入 %1 处移调提示音，正在载入画布…"), QStringLiteral("Inserted %1 transposed cue passages — opening score…")).arg(inserted);
        }
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        const QString saveName = QStringLiteral("cues_%1.musicxml").arg(obj.value(QStringLiteral("job_id")).toString());
        const QString lbl = isStrip ? (trText(QStringLiteral("清除提示音"), QStringLiteral("Strip Cue Notes")))
                                    : (trText(QStringLiteral("生成移调提示音"), QStringLiteral("Generate Cue Notes")));
        downloadSidecarArtifactAndOpen(dlUrl, saveName, true, revision, effInPlace, lbl);
    });
}

void GracefulMelodyController::runErrataDiffOnCurrent(const QString& partFilePath, const QString& partId)
{
    if (m_sidecarBusy) return;
    const QString cleanedPath = partFilePath.trimmed();
    if (cleanedPath.isEmpty() || !QFileInfo::exists(cleanedPath)) {
        m_sidecarError = trText(QStringLiteral("请先选择待核对的分谱 MusicXML 文件"), QStringLiteral("Select a part MusicXML file to compare first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString suffix = QFileInfo(cleanedPath).suffix().toLower();
    if (suffix != QStringLiteral("musicxml") && suffix != QStringLiteral("xml") && suffix != QStringLiteral("mxl")) {
        m_sidecarError = trText(QStringLiteral("分谱勘误仅支持 .musicxml / .xml / .mxl 文件"), QStringLiteral("Errata diff supports .musicxml / .xml / .mxl part files"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarError = trText(QStringLiteral("请先打开一份电子总谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    const int revision = m_scoreRevision;
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_errataReport.clear();
    m_sidecarMessage = trText(QStringLiteral("正在执行总谱 vs 分谱实音勘误比对…"), QStringLiteral("Running sounding-pitch score vs part errata diff…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QPointer<GracefulMelodyController> self(this);
    QString err;
    if (!ensureSidecarRunning(&err)) {
        QFile::remove(xmlPath);
        if (!self) return;
        m_sidecarBusy = false;
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }

    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* scoreFile = new QFile(xmlPath, multiPart);
    auto* partFile = new QFile(cleanedPath, multiPart);
    if (!scoreFile->open(QIODevice::ReadOnly) || !partFile->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarError = trText(QStringLiteral("无法读取总谱或分谱文件"), QStringLiteral("Cannot open score or part file"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    QHttpPart sp;
    sp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"score_file\"; filename=\"live_score.musicxml\""));
    sp.setBodyDevice(scoreFile);
    multiPart->append(sp);

    QHttpPart pp;
    pp.setRawHeader("Content-Disposition", makeFileDisposition(QStringLiteral("part_file"), cleanedPath));
    pp.setBodyDevice(partFile);
    multiPart->append(pp);

    if (!partId.trimmed().isEmpty()) {
        QHttpPart pidPart;
        pidPart.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"part_id\""));
        pidPart.setBody(partId.trimmed().toUtf8());
        multiPart->append(pidPart);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/errata-diff")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);

    connect(reply, &QNetworkReply::finished, this, [this, reply, scoreFile = QPointer<QFile>(scoreFile), partFile = QPointer<QFile>(partFile), xmlPath, revision]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (scoreFile) scoreFile->close();
        if (partFile) partFile->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarError = trText(QStringLiteral("比对期间总谱已更改，请重试"), QStringLiteral("Score changed during errata diff. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }

        const QJsonObject obj = doc.object();
        const QJsonObject rep = obj.value(QStringLiteral("report")).toObject();
        const QJsonObject counts = rep.value(QStringLiteral("counts_by_severity")).toObject();
        const int p0 = counts.value(QStringLiteral("P0")).toInt(0);
        const int p1 = counts.value(QStringLiteral("P1")).toInt(0);
        const int p2 = counts.value(QStringLiteral("P2")).toInt(0);
        const int total = rep.value(QStringLiteral("total_issues")).toInt(0);
        const QString pName = rep.value(QStringLiteral("part_name")).toString();
        const QString pId = rep.value(QStringLiteral("part_id")).toString();

        // Map resolved partId to staffIndex so clicking an errata row lands on the exact staff
        int resolvedStaff = 0;
        for (const auto& pv : m_partsList) {
            const auto pm = pv.toMap();
            if (pm.value(QStringLiteral("partId")).toString() == pId) {
                resolvedStaff = pm.value(QStringLiteral("staffIndex")).toInt(0);
                break;
            }
        }

        QVariantMap out;
        out[QStringLiteral("partId")] = pId;
        out[QStringLiteral("partName")] = pName;
        out[QStringLiteral("staffIndex")] = resolvedStaff;
        out[QStringLiteral("scoreMeasures")] = rep.value(QStringLiteral("score_measures")).toInt(0);
        out[QStringLiteral("partMeasures")] = rep.value(QStringLiteral("part_measures")).toInt(0);
        out[QStringLiteral("p0Count")] = p0;
        out[QStringLiteral("p1Count")] = p1;
        out[QStringLiteral("p2Count")] = p2;
        out[QStringLiteral("totalCount")] = total;
        out[QStringLiteral("items")] = rep.value(QStringLiteral("items")).toArray().toVariantList();
        out[QStringLiteral("markdown")] = obj.value(QStringLiteral("markdown")).toString();
        m_errataReport = out;
        m_sidecarBusy = false;
        m_sidecarMessage = total == 0
            ? (trText(QStringLiteral("勘误通过：%1 与总谱完全一致（0 处差异）"), QStringLiteral("Errata clean: %1 matches full score (0 issues)")).arg(pName))
            : (trText(QStringLiteral("勘误完成（%1）：发现 %2 处差异（P0=%3 · P1=%4 · P2=%5）"),
                      QStringLiteral("Errata (%1): %2 issues (P0=%3 · P1=%4 · P2=%5)"))
                   .arg(pName).arg(total).arg(p0).arg(p1).arg(p2));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
    });
}

bool GracefulMelodyController::exportErrataMarkdown()
{
    if (m_sidecarBusy) return false;
    const QString md = m_errataReport.value(QStringLiteral("markdown")).toString();
    if (md.trimmed().isEmpty()) {
        m_sidecarError = trText(QStringLiteral("当前没有可导出的勘误报告"), QStringLiteral("No errata report to export"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return false;
    }
    QString baseName = m_errataReport.value(QStringLiteral("partName")).toString().trimmed();
    baseName.replace(QRegularExpression(QStringLiteral("[\\\\/:*?\"<>|\\s]+")), QStringLiteral("_"));
    if (baseName.isEmpty()) baseName = QStringLiteral("part");
    const QString savePath = pickSaveFile(
        trText(QStringLiteral("导出排练勘误表 (Markdown)"), QStringLiteral("Export Errata Report (Markdown)")),
        QStringLiteral("errata_%1.md").arg(baseName),
        QStringLiteral("Markdown (*.md)"));
    if (savePath.isEmpty()) return false;
    if (!writeAtomic(savePath, md.toUtf8())) {
        m_sidecarError = trText(QStringLiteral("无法写入勘误报告文件"), QStringLiteral("Failed to write errata report"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return false;
    }
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("已导出勘误表：%1"), QStringLiteral("Exported errata report: %1")).arg(QFileInfo(savePath).fileName());
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);
    return true;
}

void GracefulMelodyController::runPropagateBowingsOnCurrent(
    const QString& sourcePartId, const QStringList& targetPartIds, const QString& measureRange,
    bool includeBowings, bool includeArticulations, bool includeFingerings, bool includeSlurs, bool tagRehearsalLayer, bool inPlace,
    bool overwriteExisting, bool requireSameDuration)
{
    if (m_sidecarBusy) return;
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
    const QString srcPid = sourcePartId.trimmed();
    QStringList cleanTargets;
    for (const QString& t : targetPartIds) {
        const QString c = t.trimmed();
        if (!c.isEmpty() && c != srcPid && !cleanTargets.contains(c)) {
            cleanTargets.append(c);
        }
    }
    if (srcPid.isEmpty() || cleanTargets.isEmpty()) {
        m_sidecarError = trText(QStringLiteral("请选择 1 个源声部和至少 1 个目标声部"), QStringLiteral("Select one source part and at least one distinct target part"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!includeBowings && !includeArticulations && !includeFingerings && !includeSlurs) {
        m_sidecarError = trText(QStringLiteral("请至少勾选一项要同步的记号（弓法/奏法/指法/连线）"), QStringLiteral("Enable at least one marking category to propagate"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    int startBar = 1;
    int endBar = std::max(1, m_measureCount);
    if (measureRange.trimmed().isEmpty()) {
        if (m_selectedStartBar > 0 && m_selectedEndBar >= m_selectedStartBar) {
            startBar = m_selectedStartBar;
            endBar = m_selectedEndBar;
        }
    } else if (!parseMeasureRange(measureRange, m_measureCount, startBar, endBar)) {
        m_sidecarError = trText(QStringLiteral("小节范围无效，请使用如 1-32 或排练号 A-C"), QStringLiteral("Invalid measure range (use e.g. 1-32 or A-C)"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarError = trText(QStringLiteral("请先打开一份多声部电子总谱"), QStringLiteral("Open a multi-part electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    const int revision = m_scoreRevision;
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在同步首席弓法与连线（第 %1–%2 小节）…"), QStringLiteral("Propagating concertmaster bowings (bars %1–%2)…")).arg(startBar).arg(endBar);
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QPointer<GracefulMelodyController> self(this);
    QString err;
    if (!ensureSidecarRunning(&err)) {
        QFile::remove(xmlPath);
        if (!self) return;
        m_sidecarBusy = false;
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }

    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱数据"), QStringLiteral("Cannot read temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);

    auto addField = [multiPart](const QString& name, const QString& value) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(name));
        p.setBody(value.toUtf8());
        multiPart->append(p);
    };
    addField(QStringLiteral("source_part_id"), srcPid);
    addField(QStringLiteral("target_part_ids"), cleanTargets.join(QStringLiteral(",")));
    addField(QStringLiteral("start_bar"), QString::number(startBar));
    addField(QStringLiteral("end_bar"), QString::number(endBar));
    addField(QStringLiteral("include_bowings"), includeBowings ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("include_articulations"), includeArticulations ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("include_fingerings"), includeFingerings ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("include_slurs"), includeSlurs ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("require_same_duration"), requireSameDuration ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("overwrite_existing"), overwriteExisting ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("tag_as_rehearsal_layer"), tagRehearsalLayer ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("pencil_color"), QStringLiteral("#1E40AF"));

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/propagate-bowings")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);

    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, revision, effInPlace]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarError = trText(QStringLiteral("处理期间总谱已更改，请重试"), QStringLiteral("Score changed while processing. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const int bow = meta.value(QStringLiteral("bowings_copied")).toInt(0);
        const int art = meta.value(QStringLiteral("articulations_copied")).toInt(0);
        const int fing = meta.value(QStringLiteral("fingerings_copied")).toInt(0);
        const int slur = meta.value(QStringLiteral("slurs_copied")).toInt(0);
        const int totalCopied = bow + art + fing + slur;
        if (totalCopied <= 0) {
            m_sidecarBusy = false;
            m_sidecarMessage = trText(QStringLiteral("所选区间内未找到可同步的新增弓法/奏法/连线（目标声部可能已有同类记号或节奏不同）"), QStringLiteral("No new bowings/articulations/slurs matched in selected range"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        m_sidecarMessage = trText(QStringLiteral("已同步弓法 %1 · 奏法 %2 · 指法 %3 · 连线 %4，正在载入画布…"), QStringLiteral("Copied bowings %1 · artics %2 · fingerings %3 · slurs %4 — opening…")).arg(bow).arg(art).arg(fing).arg(slur);
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();
        if (jid.isEmpty()) jid = QUuid::createUuid().toString(QUuid::Id128).left(8);
        const QString saveName = QStringLiteral("bowings_%1.musicxml").arg(jid);
        downloadSidecarArtifactAndOpen(dlUrl, saveName, true, revision, effInPlace,
                                       trText(QStringLiteral("首席弓法同步"), QStringLiteral("Propagate Bowings")));
    });
}

void GracefulMelodyController::runVideCutOnCurrent(const QString& measureRange, const QString& mode,
                                                   const QString& cutId, bool preserveMeasureNumbers, bool inPlace)
{
    if (m_sidecarBusy) return;
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
    int startBar = 0;
    int endBar = 0;
    if (measureRange.trimmed().isEmpty()) {
        if (m_selectedStartBar > 0 && m_selectedEndBar >= m_selectedStartBar) {
            startBar = m_selectedStartBar;
            endBar = m_selectedEndBar;
        } else {
            m_sidecarError = trText(QStringLiteral("请输入要删节的小节范围（如 25-40 或 B-C），或在画布中框选区间"), QStringLiteral("Enter a measure range to cut (e.g. 25-40 or B-C) or select bars in the canvas"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
    } else if (!parseMeasureRange(measureRange, m_measureCount, startBar, endBar)) {
        m_sidecarError = trText(QStringLiteral("删节小节范围无效，请检查编号或排练号"), QStringLiteral("Invalid Vi–de cut measure range"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    const QString normMode = (mode.trimmed().toLower() == QStringLiteral("excise"))
        ? QStringLiteral("excise") : QStringLiteral("mark");
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    const int revision = m_scoreRevision;
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = (normMode == QStringLiteral("excise"))
        ? (trText(QStringLiteral("正在生成删节演出稿（切除第 %1–%2 小节并继承拍/调/谱号）…"), QStringLiteral("Generating excised performing copy (cutting bars %1–%2)…")).arg(startBar).arg(endBar))
        : (trText(QStringLiteral("正在写入 Vi– / –de 演出删节标记（第 %1–%2 小节）…"), QStringLiteral("Writing Vi– / –de cut markers (bars %1–%2)…")).arg(startBar).arg(endBar));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QPointer<GracefulMelodyController> self(this);
    QString err;
    if (!ensureSidecarRunning(&err)) {
        QFile::remove(xmlPath);
        if (!self) return;
        m_sidecarBusy = false;
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }

    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱数据"), QStringLiteral("Cannot read temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);

    auto addField = [multiPart](const QString& name, const QString& value) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(name));
        p.setBody(value.toUtf8());
        multiPart->append(p);
    };
    addField(QStringLiteral("start_bar"), QString::number(startBar));
    addField(QStringLiteral("end_bar"), QString::number(endBar));
    addField(QStringLiteral("mode"), normMode);
    addField(QStringLiteral("cut_id"), cutId.trimmed().isEmpty() ? QStringLiteral("1") : cutId.trimmed());
    addField(QStringLiteral("preserve_measure_numbers"), preserveMeasureNumbers ? QStringLiteral("true") : QStringLiteral("false"));

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/vide-cut")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);

    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, normMode, revision, effInPlace]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarError = trText(QStringLiteral("处理期间总谱已更改，请重试"), QStringLiteral("Score changed while processing. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const int cutLen = meta.value(QStringLiteral("cut_measure_count")).toInt(0);
        const int rem = meta.value(QStringLiteral("remaining_measures")).toInt(0);
        m_sidecarMessage = (normMode == QStringLiteral("excise"))
            ? (trText(QStringLiteral("已生成删节演出稿（切除 %1 小节，余 %2 小节），正在载入画布…"), QStringLiteral("Excised %1 bars (%2 remaining) — opening…")).arg(cutLen).arg(rem))
            : (trText(QStringLiteral("已标注 Vi–de 删节（%1 小节），正在载入画布…"), QStringLiteral("Marked Vi–de cut (%1 bars) — opening…")).arg(cutLen));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();
        if (jid.isEmpty()) jid = QUuid::createUuid().toString(QUuid::Id128).left(8);
        const QString saveName = QStringLiteral("vide_%1.musicxml").arg(jid);
        const QString lbl = (normMode == QStringLiteral("excise"))
            ? (trText(QStringLiteral("Vi–de 切除演出稿"), QStringLiteral("Vi–de Excise Cut")))
            : (trText(QStringLiteral("Vi–de 演出删节标记"), QStringLiteral("Vi–de Cut Markers")));
        downloadSidecarArtifactAndOpen(dlUrl, saveName, true, revision, effInPlace, lbl);
    });
}

void GracefulMelodyController::runRehearsalLayerOnCurrent(const QString& action, const QString& urtextFilePath, bool inPlace)
{
    if (m_sidecarBusy) return;
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
    const QString act = action.trimmed().toLower();
    if (act != QStringLiteral("inspect") && act != QStringLiteral("tag") && act != QStringLiteral("strip")) {
        return;
    }
    // Fast sub-10ms native Rust inspection without waking the Python sidecar!
    if (act == QStringLiteral("inspect")) {
        const QString rustExe = findRustBinary();
        const QString xmlPath = exportCurrentScoreTempXml();
        if (xmlPath.isEmpty()) {
            m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (!rustExe.isEmpty()) {
            QProcess proc;
            proc.start(rustExe, { QStringLiteral("rehearsal-info"), xmlPath });
            if (proc.waitForFinished(5000) && proc.exitStatus() == QProcess::NormalExit && proc.exitCode() == 0) {
                const QJsonDocument doc = QJsonDocument::fromJson(proc.readAllStandardOutput());
                QFile::remove(xmlPath);
                if (doc.isObject()) {
                    const int cnt = doc.object().value(QStringLiteral("total_rehearsal_elements")).toInt(0);
                    const double ms = doc.object().value(QStringLiteral("elapsed_ms")).toDouble(0.0);
                    m_rehearsalLayerCount = cnt;
                    m_sidecarError.clear();
                    m_sidecarMessage = trText(QStringLiteral("排练层检视：当前总谱包含 %1 处排练批注 (%2 ms)"), QStringLiteral("Rehearsal scan: %1 rehearsal markings (%2 ms)")).arg(cnt).arg(ms, 0, 'f', 1);
                    setStatusBanner(m_sidecarMessage, ms);
                    emit sidecarStateChanged();
                    broadcastStateToAllInstances(this);
                    return;
                }
            }
        }
        QFile::remove(xmlPath);
    }
    const QString cleanedUrtext = urtextFilePath.trimmed();
    if (act == QStringLiteral("tag")) {
        if (cleanedUrtext.isEmpty() || !QFileInfo::exists(cleanedUrtext)) {
            m_sidecarError = trText(QStringLiteral("请选择原典版基准乐谱 (.musicxml / .mxl)"), QStringLiteral("Select an Urtext baseline file (.musicxml / .mxl)"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QString suffix = QFileInfo(cleanedUrtext).suffix().toLower();
        if (suffix != QStringLiteral("musicxml") && suffix != QStringLiteral("xml") && suffix != QStringLiteral("mxl")) {
            m_sidecarError = trText(QStringLiteral("原典版基准文件仅支持 .musicxml / .xml / .mxl"), QStringLiteral("Urtext baseline must be .musicxml / .xml / .mxl"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
    }

    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    const int revision = m_scoreRevision;
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = (act == QStringLiteral("inspect"))
        ? (trText(QStringLiteral("正在检视排练铅笔层标记…"), QStringLiteral("Inspecting rehearsal pencil layer…")))
        : ((act == QStringLiteral("tag"))
            ? (trText(QStringLiteral("正在对照原典版标蓝排练批注…"), QStringLiteral("Tagging rehearsal layer against Urtext…")))
            : (trText(QStringLiteral("正在剥离排练铅笔层恢复原典版 (Urtext)…"), QStringLiteral("Stripping rehearsal layer to restore Urtext…"))));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QPointer<GracefulMelodyController> self(this);
    QString err;
    if (!ensureSidecarRunning(&err)) {
        QFile::remove(xmlPath);
        if (!self) return;
        m_sidecarBusy = false;
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }

    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱数据"), QStringLiteral("Cannot read temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);

    QPointer<QFile> ufPtr;
    if (act == QStringLiteral("tag")) {
        auto* uf = new QFile(cleanedUrtext, multiPart);
        if (!uf->open(QIODevice::ReadOnly)) {
            delete multiPart;
            QFile::remove(xmlPath);
            m_sidecarBusy = false;
            m_sidecarError = trText(QStringLiteral("无法读取原典版基准文件"), QStringLiteral("Cannot read Urtext baseline file"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        ufPtr = uf;
        QHttpPart up;
        up.setRawHeader("Content-Disposition", makeFileDisposition(QStringLiteral("urtext_file"), cleanedUrtext));
        up.setBodyDevice(uf);
        multiPart->append(up);
    }

    auto addField = [multiPart](const QString& name, const QString& value) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(name));
        p.setBody(value.toUtf8());
        multiPart->append(p);
    };
    addField(QStringLiteral("action"), act);
    addField(QStringLiteral("pencil_color"), QStringLiteral("#1E40AF"));

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/rehearsal-layer")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);

    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), ufPtr, xmlPath, act, revision, effInPlace]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        if (ufPtr) ufPtr->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarError = trText(QStringLiteral("处理期间总谱已更改，请重试"), QStringLiteral("Score changed while processing. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        if (act == QStringLiteral("inspect")) {
            m_rehearsalLayerCount = meta.value(QStringLiteral("total_rehearsal_layer_items")).toInt(0);
            m_sidecarBusy = false;
            m_sidecarMessage = trText(QStringLiteral("当前总谱包含 %1 处排练铅笔层标记"), QStringLiteral("Score contains %1 rehearsal pencil-layer markings")).arg(m_rehearsalLayerCount);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (act == QStringLiteral("strip")) {
            const int removed = meta.value(QStringLiteral("removed_rehearsal_layer_items")).toInt(0);
            if (removed <= 0) {
                m_rehearsalLayerCount = 0;
                m_sidecarBusy = false;
                m_sidecarMessage = trText(QStringLiteral("当前总谱不含排练铅笔层标记，已是纯净原典版"), QStringLiteral("No rehearsal layer markings found — already Urtext"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            m_sidecarMessage = trText(QStringLiteral("已剥离 %1 处排练标记，正在载入原典版…"), QStringLiteral("Stripped %1 rehearsal markings — opening Urtext…")).arg(removed);
        } else {
            const int totalOnLayer = meta.value(QStringLiteral("total_rehearsal_layer_items")).toInt(0);
            if (totalOnLayer <= 0) {
                m_rehearsalLayerCount = 0;
                m_sidecarBusy = false;
                m_sidecarMessage = trText(QStringLiteral("当前总谱与原典版完全一致，无新增排练批注"), QStringLiteral("Score matches Urtext baseline — no rehearsal annotations found"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            m_sidecarMessage = trText(QStringLiteral("已标记排练铅笔层（共 %1 处标蓝），正在载入画布…"), QStringLiteral("Tagged rehearsal layer (%1 items) — opening…")).arg(totalOnLayer);
        }
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();
        if (jid.isEmpty()) jid = QUuid::createUuid().toString(QUuid::Id128).left(8);
        const QString saveName = QStringLiteral("rehearsal_%1_%2.musicxml").arg(act, jid);
        const QString lbl = (act == QStringLiteral("strip"))
            ? (trText(QStringLiteral("剥离排练铅笔层"), QStringLiteral("Strip Rehearsal Layer")))
            : (trText(QStringLiteral("标蓝排练铅笔层"), QStringLiteral("Tag Rehearsal Layer")));
        downloadSidecarArtifactAndOpen(dlUrl, saveName, true, revision, effInPlace, lbl);
    });
}
