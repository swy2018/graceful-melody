/*
 * SPDX-License-Identifier: GPL-3.0-only
 * 丝竹雅韵 (Graceful Melody) — Native C++20/Qt6 Orchestral Studio Controller
 */

#include "gracefulmelodycontroller_internal.h"
#include <QNetworkProxy>
#include <QThread>

using namespace mu::appshell;
using namespace mu::appshell::gm_internal;
using namespace mu::notation;
using namespace mu::engraving;
using namespace muse;
using namespace muse::actions;

void GracefulMelodyController::runJianpuFromCurrent(const QString& mode, int partIndex)
{
    if (m_sidecarBusy) return;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarError = trText(QStringLiteral("请先打开一份五线谱"), QStringLiteral("Open a staff score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    ++m_jianpuGeneration;
    m_lastJianpuPdfPath.clear();
    m_jianpuPreviewPath.clear();
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在生成简谱视图…"), QStringLiteral("Converting staff score to Jianpu…"));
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
    addField(QStringLiteral("mode"), mode == QStringLiteral("fixed") ? QStringLiteral("fixed") : QStringLiteral("movable"));
    addField(QStringLiteral("part_index"), QString::number(std::max(0, partIndex)));

    QNetworkReply* reply = m_nam->post(QNetworkRequest(QUrl(sidecarBaseUrl() + QStringLiteral("/api/jianpu/from-musicxml"))), multiPart);
    multiPart->setParent(reply);

    connect(reply, &QNetworkReply::finished, this, [this, reply, xmlPath, generation = m_jianpuGeneration]() {
        if (generation != m_jianpuGeneration) {
            reply->deleteLater();
            QFile::remove(xmlPath);
            m_sidecarBusy = false;
            m_sidecarError = trText(QStringLiteral("原谱已变化，请重新生成简谱"), QStringLiteral("Score changed. Generate Jianpu again."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QFile::remove(xmlPath);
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
        m_jianpuText = obj.value(QStringLiteral("text")).toString();
        const QString pngUrl = obj.value(QStringLiteral("png_url")).toString();
        const QString pdfUrl = obj.value(QStringLiteral("pdf_url")).toString();
        m_lastJianpuPdfPath.clear();
        m_sidecarBusy = false;
        m_sidecarMessage = trText(QStringLiteral("简谱草稿：%1（%2 · %3），请核对声部和时值"),
                                  QStringLiteral("Jianpu draft: %1 (%2 · %3). Check voice and rhythm."))
                               .arg(obj.value(QStringLiteral("part_name")).toString(),
                                    obj.value(QStringLiteral("key_label")).toString(),
                                    obj.value(QStringLiteral("time_sig")).toString());
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        for (auto* peer : activeInstances()) emit peer->jianpuGenerated(m_jianpuText);
        if (!pngUrl.isEmpty()) {
            downloadSidecarArtifactAndOpen(pngUrl, QStringLiteral("jianpu_%1.png").arg(QUuid::createUuid().toString(QUuid::Id128).left(8)), false);
        }
        if (pdfUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            const QUrl u(sidecarBaseUrl() + pdfUrl);
            QNetworkReply* pdfReply = m_nam->get(QNetworkRequest(u));
            connect(pdfReply, &QNetworkReply::finished, this, [this, pdfReply, generation = m_jianpuGeneration]() {
                if (generation != m_jianpuGeneration) { pdfReply->deleteLater(); return; }
                const QByteArray bytes = pdfReply->readAll();
                const auto perr = pdfReply->error();
                pdfReply->deleteLater();
                if (perr == QNetworkReply::NoError && completeScorePdf(bytes)) {
                    const QString outPdf = userExportsDir() + QStringLiteral("/jianpu_a4_%1.pdf").arg(QUuid::createUuid().toString(QUuid::Id128).left(6));
                    if (writeAtomic(outPdf, bytes)) {
                        m_lastJianpuPdfPath = outPdf;
                        emit sidecarStateChanged();
                        broadcastStateToAllInstances(this);
                        return;
                    }
                }
                m_sidecarError = trText(QStringLiteral("简谱 PDF 保存失败"), QStringLiteral("Cannot save Jianpu PDF"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
            });
        } else {
            m_sidecarError = trText(QStringLiteral("简谱 PDF 生成失败或文件不完整"), QStringLiteral("Cannot generate Jianpu PDF"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        }
    });
}

void GracefulMelodyController::exportJianpuPdf()
{
    if (m_lastJianpuPdfPath.isEmpty() || !QFileInfo::exists(m_lastJianpuPdfPath)) {
        setStatusBanner(trText(QStringLiteral("请先点击上方「生成首调/固定调简谱」"), QStringLiteral("Generate Jianpu first")));
        return;
    }
    const auto source = m_lastJianpuPdfPath;
    const auto generation = m_jianpuGeneration;
    QString baseName = m_scoreTitle.trimmed().isEmpty() ? QStringLiteral("jianpu") : (m_scoreTitle.trimmed() + QStringLiteral("_简谱"));
    baseName.replace(QRegularExpression(QStringLiteral("[\\\\/:*?\"<>|]")), QStringLiteral("_"));
    const QString savePath = pickSaveFile(
        trText(QStringLiteral("导出简谱 A4 高清矢量 PDF"), QStringLiteral("Export Jianpu A4 Vector PDF")),
        baseName + QStringLiteral(".pdf"),
        QStringLiteral("PDF Document (*.pdf)"));
    if (savePath.isEmpty()) return;
    if (generation != m_jianpuGeneration || source != m_lastJianpuPdfPath) {
        setStatusBanner(trText(QStringLiteral("简谱已变化，请重新导出"), QStringLiteral("Jianpu changed. Export again.")));
        return;
    }
    if (!pdfDestination(savePath)) {
        setStatusBanner(trText(QStringLiteral("请选择 .pdf 扩展名，未写入文件"), QStringLiteral("Use a .pdf extension. No file was written.")));
        return;
    }
    QFile src(source);
    const auto bytes = src.open(QIODevice::ReadOnly) ? src.readAll() : QByteArray();
    const bool valid = src.error() == QFileDevice::NoError && completeScorePdf(bytes);
    src.close();
    if (valid && writeAtomic(savePath, bytes)) {
        setStatusBanner(trText(QStringLiteral("已导出简谱 A4 PDF：%1"), QStringLiteral("Exported Jianpu PDF: %1")).arg(QFileInfo(savePath).fileName()));
        revealFileInExplorer(savePath);
    } else {
        setStatusBanner(trText(QStringLiteral("简谱 PDF 写入失败"), QStringLiteral("Failed to save Jianpu PDF")));
    }
}

// =========================================================================
// Modular In-App Extension & Model Center (Zero-PyTorch GGUF / Audiveris / SF2)
// =========================================================================

void GracefulMelodyController::refreshExtensionPacks()
{
    const QString ud = userDataRoot();
    const QString rt = findBundledRuntimeRoot();

    // 1. Tier 3 90.05% Handwritten Symphony OMR (GGUF Q4_K_M + Vulkan llama-mtmd-cli)
    const QString ggufDir = ud + QStringLiteral("/models/handwritten_omr_gguf");
    const QString devRoot = qEnvironmentVariable("GRACEFUL_MELODY_DEV_ROOT").trimmed();
    const QString ggufDevDir = devRoot.isEmpty() ? QString() : (devRoot + QStringLiteral("/models/handwritten_omr_gguf"));
    auto hasGgufIn = [](const QString& d) {
        if (d.isEmpty()) return false;
        QDir dir(d);
        if (!dir.exists()) return false;
#ifdef Q_OS_WIN
        const bool hasExe = QFileInfo::exists(d + QStringLiteral("/engine/llama-mtmd-cli.exe"));
#else
        const bool hasExe = QFileInfo::exists(d + QStringLiteral("/engine/llama-mtmd-cli"));
#endif
        const auto models = dir.entryList({ QStringLiteral("*.gguf") }, QDir::Files);
        const bool hasGguf = std::any_of(models.begin(), models.end(), [](const QString& f) { return f.startsWith(QStringLiteral("mmproj")); })
                             && std::any_of(models.begin(), models.end(), [](const QString& f) { return !f.startsWith(QStringLiteral("mmproj")); });
        return hasExe && hasGguf;
    };
    const bool ggufInstalled = hasGgufIn(ggufDir) || hasGgufIn(ggufDevDir);

    // 2. Audiveris 5.11 Printed OMR Dual-Engine Pack
    const QString audUserDir = ud + QStringLiteral("/extensions/audiveris");
#ifdef Q_OS_WIN
    const bool audInstalled = QFileInfo::exists(audUserDir + QStringLiteral("/Audiveris/Audiveris.exe"))
                              || (!rt.isEmpty() && QFileInfo::exists(rt + QStringLiteral("/audiveris/Audiveris/Audiveris.exe")));
#else
    const bool audInstalled = QFileInfo::exists(audUserDir + QStringLiteral("/Audiveris/bin/Audiveris"))
                              || QFileInfo::exists(audUserDir + QStringLiteral("/Audiveris.app/Contents/MacOS/Audiveris"))
                              || QFileInfo::exists(QStringLiteral("/Applications/Audiveris.app/Contents/MacOS/Audiveris"))
                              || (!rt.isEmpty() && QFileInfo::exists(rt + QStringLiteral("/audiveris/Audiveris/bin/Audiveris")));
#endif

    // 3. High-Quality Orchestral SoundFont Pack (bundled in app sound/ on v1.0.0-beta2+, fallback to user soundfonts/)
    const QString sfDir = ud + QStringLiteral("/soundfonts");
    const QString appDir = QCoreApplication::applicationDirPath();
#ifdef Q_OS_MAC
    const QString bundledSf = QDir::cleanPath(appDir + QStringLiteral("/../Resources/sound/FluidR3Mono_GM.sf3"));
#else
    const QString bundledSf = QDir::cleanPath(appDir + QStringLiteral("/../sound/FluidR3Mono_GM.sf3"));
#endif
    const bool isolatedExtQa = qEnvironmentVariableIsSet("GM_QA_EXT_MOCK") || qEnvironmentVariableIsSet("GM_QA_SUPPORT");
    const bool sfBundled = !isolatedExtQa && QFileInfo::exists(bundledSf);
    const bool sfUserInstalled = QFileInfo::exists(sfDir + QStringLiteral("/FluidR3Mono_GM.sf3"));
    const bool sfInstalled = sfBundled || sfUserInstalled;

    // Open-Core GPL-3.0 Extension Center: open-source SoundFont packs (proprietary OMR connects via GracefulOMR Pro API)
    QVariantList packs;
    {
        QVariantMap p;
        p[QStringLiteral("id")] = QStringLiteral("orchestral_soundfont");
        p[QStringLiteral("nameZh")] = QStringLiteral("管弦乐团增强音色库 (FluidR3Mono GM)");
        p[QStringLiteral("nameEn")] = QStringLiteral("Orchestral Enhanced SoundFont (FluidR3Mono GM)");
        p[QStringLiteral("descZh")] = sfBundled
            ? QStringLiteral("免费开源管弦乐团 SF3 音色库，已随安装包内置并自动加载（与默认 MS Basic 音色库共同在「混音」中即开即用）。")
            : QStringLiteral("免费开源高品质管弦乐团 SF3 音色库，显著提升弦乐/木管/铜管实时试听质感，下载后可在「混音」中即时选用。");
        p[QStringLiteral("descEn")] = sfBundled
            ? QStringLiteral("Built-in open-source orchestral SF3 SoundFont, preloaded alongside MS Basic in the Mixer out of the box.")
            : QStringLiteral("Open-source orchestral SF3 SoundFont for richer live string, woodwind, and brass playback.");
        p[QStringLiteral("sizeLabel")] = QStringLiteral("~19 MB");
        p[QStringLiteral("assetPrefix")] = QStringLiteral("GracefulMelody-Ext-OrchestralSF");
        p[QStringLiteral("installDir")] = sfBundled ? QFileInfo(bundledSf).absolutePath() : sfDir;
        p[QStringLiteral("bundled")] = sfBundled;
        p[QStringLiteral("installed")] = sfInstalled;
        p[QStringLiteral("canUninstall")] = sfUserInstalled && !sfBundled;
        packs.append(p);
    }

    auto isValidHttpEndpoint = [](const QString& rawUrl) -> bool {
        const QUrl u(rawUrl.trimmed());
        const QString sch = u.scheme().toLower();
        const QString host = u.host().toLower();
        if (!u.isValid() || (sch != QStringLiteral("http") && sch != QStringLiteral("https"))
            || host.isEmpty() || !u.userInfo().isEmpty()) {
            return false;
        }
        if (sch == QStringLiteral("http") && host != QStringLiteral("localhost")) {
            QHostAddress addr;
            if (!addr.setAddress(host) || !addr.isLoopback()) return false;
        }
        return true;
    };

    auto isValidExternalOmr = [&]() -> bool {
        const QString envUrl = qEnvironmentVariable("SYMSCORE_EXTERNAL_OMR_URL").trimmed();
        if (!envUrl.isEmpty()) {
            return isValidHttpEndpoint(envUrl);
        }
        const QString envCmd = qEnvironmentVariable("SYMSCORE_EXTERNAL_OMR_CMD").trimmed();
        if (!envCmd.isEmpty()) {
            QFileInfo fi(envCmd);
            QString resolved = fi.isFile() ? fi.canonicalFilePath() : QStandardPaths::findExecutable(envCmd);
            if (resolved.isEmpty() || !QFileInfo(resolved).isFile()) return false;
#ifdef Q_OS_WIN
            static const QSet<QString> forbidden {
                QStringLiteral("cmd"), QStringLiteral("bat"), QStringLiteral("ps1"),
                QStringLiteral("vbs"), QStringLiteral("js"), QStringLiteral("jse"),
                QStringLiteral("wsf"), QStringLiteral("wsh"), QStringLiteral("com")
            };
            if (forbidden.contains(QFileInfo(resolved).suffix().toLower())) return false;
#endif
            return true;
        }
        const QString baseDir = userDataRoot();
        QFile cfgFile(baseDir + QStringLiteral("/omr_provider_config.json"));
        if (cfgFile.open(QIODevice::ReadOnly)) {
            const auto cfgObj = QJsonDocument::fromJson(cfgFile.readAll()).object();
            const QString ep = cfgObj.value(QStringLiteral("endpoint")).toString().trimmed();
            if (!ep.isEmpty() && isValidHttpEndpoint(ep)) {
                return true;
            }
        }
        const QString officialUrl = qEnvironmentVariable("GRACEFUL_OMR_OFFICIAL_ENDPOINT").trimmed();
        if (!officialUrl.isEmpty() && isValidHttpEndpoint(officialUrl)) {
            return true;
        }
#ifdef Q_OS_WIN
        return QFileInfo(baseDir + QStringLiteral("/extensions/graceful_omr_engine/graceful-omr-engine.exe")).isFile();
#else
        return QFileInfo(baseDir + QStringLiteral("/extensions/graceful_omr_engine/graceful-omr-engine")).isFile();
#endif
    };
    const bool extReady = isValidExternalOmr();

    m_handwrittenGgufReady = ggufInstalled;
    m_audiverisReady = audInstalled;
    m_externalOmrReady = extReady;
    m_extensionPacks = packs;
    emit extensionsStateChanged();
    if (m_inited) broadcastStateToAllInstances(this);
}

void GracefulMelodyController::openSoundFontsFolder()
{
    ensureUserSoundFontDirRegistered();
    const QString sfDir = QDir::cleanPath(userDataRoot() + QStringLiteral("/soundfonts"));
    QDir().mkpath(sfDir);
    QDesktopServices::openUrl(QUrl::fromLocalFile(sfDir));
}

bool GracefulMelodyController::hasCliExternalOmr() const
{
    const QString envCmd = qEnvironmentVariable("SYMSCORE_EXTERNAL_OMR_CMD").trimmed();
    if (!envCmd.isEmpty()) {
        QFileInfo fi(envCmd);
        QString resolved = fi.isFile() ? fi.canonicalFilePath() : QStandardPaths::findExecutable(envCmd);
        if (resolved.isEmpty() || !QFileInfo(resolved).isFile()) return false;
#ifdef Q_OS_WIN
        static const QSet<QString> forbidden {
            QStringLiteral("cmd"), QStringLiteral("bat"), QStringLiteral("ps1"),
            QStringLiteral("vbs"), QStringLiteral("js"), QStringLiteral("jse"),
            QStringLiteral("wsf"), QStringLiteral("wsh"), QStringLiteral("com")
        };
        if (forbidden.contains(QFileInfo(resolved).suffix().toLower())) return false;
#endif
        return true;
    }
    const QString baseDir = userDataRoot();
#ifdef Q_OS_WIN
    return QFileInfo(baseDir + QStringLiteral("/extensions/graceful_omr_engine/graceful-omr-engine.exe")).isFile();
#else
    return QFileInfo(baseDir + QStringLiteral("/extensions/graceful_omr_engine/graceful-omr-engine")).isFile();
#endif
}

void GracefulMelodyController::cancelAllOmrRefreshes()
{
    // D3-2: Invalidate & abort read-only status/channel refreshes across ALL windows without touching license-mutation locks
    QList<QPointer<GracefulMelodyController>> allInsts;
    for (auto* item : activeInstances()) allInsts.append(item);
    for (auto inst : allInsts) {
        if (!inst) continue;
        ++inst->m_omrRefreshSeq;
        inst->m_omrProviderRefreshing = false;
        if (inst->m_omrProviderReply) {
            inst->m_omrProviderReply->disconnect(inst);
            inst->m_omrProviderReply->abort();
            inst->m_omrProviderReply->deleteLater();
            inst->m_omrProviderReply = nullptr;
        }
        if (inst->m_billingChannelsReply) {
            inst->m_billingChannelsReply->disconnect(inst);
            inst->m_billingChannelsReply->abort();
            inst->m_billingChannelsReply->deleteLater();
            inst->m_billingChannelsReply = nullptr;
        }
    }
}

namespace {
QString maskOmrLicenseKey(const QString& rawKey)
{
    const QString k = rawKey.trimmed();
    if (k.isEmpty()) return QString();
    if (k.size() <= 10) return k.left(3) + QStringLiteral("****");
    return k.left(8) + QStringLiteral("****") + k.right(4);
}

QString hashOmrLicenseKey(const QString& rawKey)
{
    const QString k = rawKey.trimmed();
    if (k.isEmpty()) return QString();
    return QString::fromLatin1(QCryptographicHash::hash(k.toUtf8(), QCryptographicHash::Sha256).toHex()).toLower();
}

bool parseValidOmrEndpoint(const QString& rawUrl, QString* outNormalized, QString* outBaseUrl,
                           QString* outOrigin, QString* outRedacted, QString* outErr = nullptr)
{
    const QString cleaned = rawUrl.trimmed();
    if (cleaned.isEmpty()) {
        if (outErr) *outErr = QStringLiteral("Empty endpoint URL");
        return false;
    }
    for (const QChar ch : cleaned) {
        const ushort uc = ch.unicode();
        if (uc <= 32 || uc == 127 || ch == QLatin1Char('\\')) {
            if (outErr) *outErr = QStringLiteral("Invalid characters in endpoint URL");
            return false;
        }
    }
    const QUrl u(cleaned, QUrl::StrictMode);
    const QString sch = u.scheme().toLower();
    const QString host = u.host().toLower();
    const int rawPort = u.port();
    if (!u.isValid() || (sch != QStringLiteral("http") && sch != QStringLiteral("https"))
        || host.isEmpty() || u.authority().contains(QLatin1Char('@'))
        || !u.userName().isNull() || !u.password().isNull()
        || (rawPort != -1 && (rawPort < 1 || rawPort > 65535))) {
        if (outErr) *outErr = QStringLiteral("Invalid HTTP/HTTPS endpoint URL");
        return false;
    }
    if (sch == QStringLiteral("http") && host != QStringLiteral("localhost")) {
        QHostAddress addr;
        if (!addr.setAddress(host) || !addr.isLoopback()) {
            if (outErr) *outErr = QStringLiteral("Non-loopback endpoints must use HTTPS");
            return false;
        }
    }
    const int port = (rawPort > 0) ? rawPort : (sch == QStringLiteral("https") ? 443 : 80);
    if (outOrigin) *outOrigin = QStringLiteral("%1://%2:%3").arg(sch, host).arg(port);

    QString path = u.path();
    while (path.endsWith(QLatin1Char('/'))) path.chop(1);
    const QString normPath = path.isEmpty() ? QStringLiteral("/v1/transcribe") : path;
    QUrl normU = u;
    normU.setPath(normPath);
    normU.setFragment(QString());
    if (outNormalized) *outNormalized = normU.toString();

    QUrl redU = normU;
    redU.setQuery(QString());
    if (outRedacted) *outRedacted = redU.toString();

    QString basePath = normPath;
    if (basePath.endsWith(QStringLiteral("/v1/transcribe"))) {
        basePath.chop(14);
    } else if (basePath.endsWith(QStringLiteral("/transcribe"))) {
        basePath.chop(11);
    }
    QUrl baseU = redU;
    baseU.setPath(basePath);
    if (outBaseUrl) *outBaseUrl = baseU.toString();
    return true;
}

bool isLoopbackHostUrl(const QUrl& u)
{
    const QString host = u.host().trimmed().toLower();
    if (host == QStringLiteral("localhost") || host.endsWith(QStringLiteral(".localhost"))) return true;
    QHostAddress addr;
    return addr.setAddress(host) && addr.isLoopback();
}

QVariantList defaultOmrPlansList()
{
    return {
        QVariantMap {
            { QStringLiteral("code"), QStringLiteral("day") },
            { QStringLiteral("label_zh"), QStringLiteral("天卡") },
            { QStringLiteral("label_en"), QStringLiteral("Day Pass") },
            { QStringLiteral("duration_days"), 1 },
            { QStringLiteral("price_cny"), 28 },
            { QStringLiteral("price_usd"), 4.99 },
        },
        QVariantMap {
            { QStringLiteral("code"), QStringLiteral("month") },
            { QStringLiteral("label_zh"), QStringLiteral("月卡") },
            { QStringLiteral("label_en"), QStringLiteral("Monthly Pass") },
            { QStringLiteral("duration_days"), 30 },
            { QStringLiteral("price_cny"), 58 },
            { QStringLiteral("price_usd"), 9.99 },
        },
        QVariantMap {
            { QStringLiteral("code"), QStringLiteral("year") },
            { QStringLiteral("label_zh"), QStringLiteral("年卡") },
            { QStringLiteral("label_en"), QStringLiteral("Annual Pass") },
            { QStringLiteral("duration_days"), 365 },
            { QStringLiteral("price_cny"), 598 },
            { QStringLiteral("price_usd"), 99.99 },
        },
    };
}
} // namespace

GracefulMelodyController::ResolvedOmrProvider GracefulMelodyController::resolveActiveOmrProvider(bool createClientIdIfMissing) const
{
    ResolvedOmrProvider r;
    const QString baseDir = userDataRoot();
    const QString cfgPath = baseDir + QStringLiteral("/omr_provider_config.json");
    auto readConfigOnce = [&](QJsonObject& outObj, bool& outExisted, bool& outParsed) {
        outObj = QJsonObject();
        outExisted = QFileInfo::exists(cfgPath);
        outParsed = false;
        if (!outExisted) return;
        for (int attempt = 0; attempt < 3; ++attempt) {
            QFile cfgFile(cfgPath);
            if (cfgFile.open(QIODevice::ReadOnly)) {
                const QJsonDocument doc = QJsonDocument::fromJson(cfgFile.readAll());
                if (doc.isObject()) {
                    outObj = doc.object();
                    outParsed = true;
                    return;
                }
            }
            if (attempt < 2) QThread::msleep(25);
        }
    };

    QJsonObject cfgObj;
    bool fileExisted = false;
    bool parsedOk = false;
    readConfigOnce(cfgObj, fileExisted, parsedOk);
    r.clientId = cfgObj.value(QStringLiteral("client_id")).toString().trimmed();
    if (r.clientId.isEmpty() && createClientIdIfMissing && (!fileExisted || parsedOk)) {
        // F1: Lock + re-read before persisting client_id so concurrent Python/C++ writes never wipe saved keys.
        QDir().mkpath(baseDir);
        QFile lockFile(baseDir + QStringLiteral("/.omr_provider_config.lock"));
        bool locked = false;
        for (int i = 0; i < 5 && !locked; ++i) {
            locked = tryProfileLock(lockFile);
            if (!locked) {
                lockFile.close();
                if (i < 4) QThread::msleep(20);
            }
        }
        if (locked) {
            readConfigOnce(cfgObj, fileExisted, parsedOk);
            r.clientId = cfgObj.value(QStringLiteral("client_id")).toString().trimmed();
            if (r.clientId.isEmpty() && (!fileExisted || parsedOk)) {
                r.clientId = QStringLiteral("gm-") + QUuid::createUuid().toString(QUuid::Id128);
                cfgObj[QStringLiteral("client_id")] = r.clientId;
                if (writeAtomic(cfgPath, QJsonDocument(cfgObj).toJson(QJsonDocument::Indented))) {
#ifndef Q_OS_WIN
                    QFile::setPermissions(cfgPath, QFileDevice::ReadOwner | QFileDevice::WriteOwner);
#endif
                }
            }
            lockFile.close();
        }
        if (r.clientId.isEmpty()) {
            r.clientId = QStringLiteral("gm-") + QUuid::createUuid().toString(QUuid::Id128);
        }
    }

    const QString envUrl = qEnvironmentVariable("SYMSCORE_EXTERNAL_OMR_URL").trimmed();
    QString envOrigin;
    bool envValid = false;
    if (!envUrl.isEmpty()) {
        envValid = parseValidOmrEndpoint(envUrl, &r.endpoint, &r.baseUrl, &envOrigin, &r.redactedEndpoint, &r.configError);
        if (envValid) {
            r.origin = envOrigin;
        } else {
            r.endpoint.clear();
            r.baseUrl.clear();
            r.origin.clear();
            r.redactedEndpoint.clear();
        }
    } else {
        const QString cfgEp = cfgObj.value(QStringLiteral("endpoint")).toString().trimmed();
        if (!cfgEp.isEmpty()) {
            if (!parseValidOmrEndpoint(cfgEp, &r.endpoint, &r.baseUrl, &r.origin, &r.redactedEndpoint, &r.configError)) {
                r.endpoint.clear();
                r.baseUrl.clear();
                r.origin.clear();
                r.redactedEndpoint.clear();
            }
        }
        if (r.endpoint.isEmpty() && cfgEp.isEmpty()) {
            const QString offUrl = qEnvironmentVariable("GRACEFUL_OMR_OFFICIAL_ENDPOINT").trimmed();
            if (!offUrl.isEmpty()) {
                parseValidOmrEndpoint(offUrl, &r.endpoint, &r.baseUrl, &r.origin, &r.redactedEndpoint, &r.configError);
            }
        }
    }

    if (!r.endpoint.isEmpty() && !r.origin.isEmpty()) {
        const QString envKey = qEnvironmentVariable("SYMSCORE_EXTERNAL_OMR_KEY").trimmed();
        if (!envKey.isEmpty() && envValid && r.origin == envOrigin) {
            r.licenseKey = envKey;
        } else {
            const QString savedKey = cfgObj.value(QStringLiteral("license_key")).toString().trimmed();
            if (!savedKey.isEmpty()) {
                QString keyOrigin = cfgObj.value(QStringLiteral("key_origin")).toString().trimmed();
                if (keyOrigin.isEmpty()) {
                    const QString cfgEp = cfgObj.value(QStringLiteral("endpoint")).toString().trimmed();
                    if (!cfgEp.isEmpty()) {
                        parseValidOmrEndpoint(cfgEp, nullptr, nullptr, &keyOrigin, nullptr);
                    }
                }
                if (!keyOrigin.isEmpty() && keyOrigin == r.origin) {
                    r.licenseKey = savedKey;
                }
            }
        }
    }
    return r;
}

void GracefulMelodyController::clearOmrStatusCache() const
{
    QFile::remove(userDataRoot() + QStringLiteral("/omr_status_cache.json"));
}

void GracefulMelodyController::saveOmrStatusCache(const QVariantMap& status, const ResolvedOmrProvider& resolved) const
{
    if (resolved.origin.isEmpty()) return;
    const QString mode = status.value(QStringLiteral("mode")).toString();
    const bool valid = status.value(QStringLiteral("valid")).toBool();
    if (!valid || (mode != QStringLiteral("licensed") && mode != QStringLiteral("unrestricted"))) {
        clearOmrStatusCache();
        return;
    }
    QVariantMap cleanSt = status;
    cleanSt.remove(QStringLiteral("cached"));
    QJsonObject wrap;
    wrap[QStringLiteral("endpoint_origin")] = resolved.origin;
    wrap[QStringLiteral("key_sha256")] = hashOmrLicenseKey(resolved.licenseKey);
    wrap[QStringLiteral("cached_at")] = QDateTime::currentDateTimeUtc().toString(Qt::ISODate);
    wrap[QStringLiteral("status")] = QJsonObject::fromVariantMap(cleanSt);
    const QString baseDir = userDataRoot();
    QDir().mkpath(baseDir);
    writeAtomic(baseDir + QStringLiteral("/omr_status_cache.json"), QJsonDocument(wrap).toJson(QJsonDocument::Compact));
}

void GracefulMelodyController::hydrateCachedOmrProviderStatus()
{
    const ResolvedOmrProvider r = resolveActiveOmrProvider(false);
    if (r.endpoint.isEmpty()) return;

    const QString expectedKeyHash = hashOmrLicenseKey(r.licenseKey);
    QFile f(userDataRoot() + QStringLiteral("/omr_status_cache.json"));
    if (f.open(QIODevice::ReadOnly)) {
        const QJsonObject wrap = QJsonDocument::fromJson(f.readAll()).object();
        f.close();
        if (wrap.value(QStringLiteral("endpoint_origin")).toString() == r.origin
            && wrap.value(QStringLiteral("key_sha256")).toString() == expectedKeyHash) {
            const QDateTime cachedAt = QDateTime::fromString(wrap.value(QStringLiteral("cached_at")).toString().trimmed(), Qt::ISODate).toUTC();
            const qint64 cacheAgeSecs = cachedAt.isValid() ? cachedAt.secsTo(QDateTime::currentDateTimeUtc()) : -1;
            const bool cacheFresh = cachedAt.isValid() && cacheAgeSecs >= -300 && cacheAgeSecs <= 30LL * 86400;
            QVariantMap st = wrap.value(QStringLiteral("status")).toObject().toVariantMap();
            const QString mode = st.value(QStringLiteral("mode")).toString();
            const bool valid = st.value(QStringLiteral("valid")).toBool();
            const bool keyRequiredOk = (mode == QStringLiteral("unrestricted")) || !r.licenseKey.isEmpty();
            if (cacheFresh && valid && keyRequiredOk && (mode == QStringLiteral("licensed") || mode == QStringLiteral("unrestricted"))) {
                bool expired = false;
                const QVariant expVar = st.value(QStringLiteral("expires_at"));
                if (expVar.isValid() && !expVar.isNull()) {
                    const QString expStr = expVar.toString().trimmed();
                    if (!expStr.isEmpty()) {
                        const QDateTime expDt = QDateTime::fromString(expStr, Qt::ISODate).toUTC();
                        if (!expDt.isValid()) {
                            expired = true;
                        } else {
                            const qint64 secsLeft = QDateTime::currentDateTimeUtc().secsTo(expDt);
                            if (secsLeft <= 0) {
                                expired = true;
                            } else {
                                st[QStringLiteral("remaining_days")] = static_cast<double>(secsLeft) / 86400.0;
                            }
                        }
                    }
                }
                if (!expired) {
                    st[QStringLiteral("configured")] = true;
                    st[QStringLiteral("endpoint")] = r.redactedEndpoint;
                    st[QStringLiteral("has_license_key")] = !r.licenseKey.isEmpty();
                    st[QStringLiteral("masked_key")] = maskOmrLicenseKey(r.licenseKey);
                    st[QStringLiteral("cached")] = true;
                    m_omrProviderStatus = st;
                    m_externalOmrReady = true;
                    emit extensionsStateChanged();
                    return;
                }
            }
        }
    }

    // No valid cache yet, but user already has a saved license key for this origin: show calm "Verifying..." instead of "Unlicensed".
    if (!r.licenseKey.isEmpty()) {
        m_omrProviderStatus = QVariantMap {
            { QStringLiteral("configured"), true },
            { QStringLiteral("reachable"), false },
            { QStringLiteral("endpoint"), r.redactedEndpoint },
            { QStringLiteral("has_license_key"), true },
            { QStringLiteral("masked_key"), maskOmrLicenseKey(r.licenseKey) },
            { QStringLiteral("valid"), false },
            { QStringLiteral("mode"), QStringLiteral("checking") },
            { QStringLiteral("plans"), defaultOmrPlansList() },
            { QStringLiteral("cached"), false },
        };
        m_externalOmrReady = true;
        emit extensionsStateChanged();
    }
}

void GracefulMelodyController::refreshOmrProviderStatus()
{
    if (m_omrLicenseBusy || m_omrProviderRefreshing) return;
    m_omrProviderRefreshing = true;
    const int refreshSeq = ++m_omrRefreshSeq;

    const ResolvedOmrProvider resolved = resolveActiveOmrProvider(true);
    if (resolved.endpoint.isEmpty()) {
        m_omrProviderRefreshing = false;
        m_omrProviderStatus = QVariantMap {
            { QStringLiteral("configured"), false },
            { QStringLiteral("reachable"), false },
            { QStringLiteral("endpoint"), QString() },
            { QStringLiteral("has_license_key"), false },
            { QStringLiteral("masked_key"), QString() },
            { QStringLiteral("client_id"), resolved.clientId },
            { QStringLiteral("valid"), false },
            { QStringLiteral("mode"), resolved.configError.isEmpty() ? QStringLiteral("unconfigured") : QStringLiteral("invalid_endpoint") },
            { QStringLiteral("trial_used"), 0 },
            { QStringLiteral("trial_limit"), 3 },
            { QStringLiteral("trial_remaining"), 3 },
            { QStringLiteral("trial_max_pages"), 10 },
            { QStringLiteral("plans"), defaultOmrPlansList() },
            { QStringLiteral("message"), resolved.configError.isEmpty()
                ? trText(QStringLiteral("未配置云端识谱服务地址；如需接入团队内网或自建节点，可展开「高级：自定义引擎节点」。"),
                         QStringLiteral("Cloud OMR endpoint not configured."))
                : (trText(QStringLiteral("服务地址配置无效："), QStringLiteral("Invalid endpoint URL: ")) + resolved.configError) },
            { QStringLiteral("cached"), false },
        };
        m_externalOmrReady = hasCliExternalOmr();
        emit extensionsStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    // Native C++ direct HTTP status check (zero Python sidecar cold-start wait!) with 1 silent cold-start retry.
    auto runAttempt = std::make_shared<std::function<void(int)>>();
    std::weak_ptr<std::function<void(int)>> weakRun = runAttempt;
    *runAttempt = [this, resolved, refreshSeq, weakRun](int attempt) {
        auto runAttempt = weakRun.lock();
        if (!runAttempt) return;
        if (refreshSeq != m_omrRefreshSeq || m_omrLicenseBusy) {
            if (refreshSeq == m_omrRefreshSeq) m_omrProviderRefreshing = false;
            return;
        }
        if (m_omrProviderReply) {
            m_omrProviderReply->disconnect(this);
            m_omrProviderReply->abort();
            m_omrProviderReply->deleteLater();
            m_omrProviderReply = nullptr;
        }
        QString statusUrlStr = resolved.baseUrl;
        while (statusUrlStr.endsWith(QLatin1Char('/'))) statusUrlStr.chop(1);
        statusUrlStr += QStringLiteral("/v1/license/status");

        const QUrl statusUrl(statusUrlStr);
        QNetworkRequest req{ statusUrl };
        req.setRawHeader("Accept", "application/json");
        req.setRawHeader("User-Agent", appUserAgent());
        req.setRawHeader("X-Graceful-Client-Id", resolved.clientId.toUtf8());
        if (!resolved.licenseKey.isEmpty()) {
            req.setRawHeader("X-License-Key", resolved.licenseKey.toUtf8());
            req.setRawHeader("Authorization", QByteArray("Bearer ") + resolved.licenseKey.toUtf8());
        }
        // Strict parity with Python _NoRedirectHandler: never leak X-License-Key across HTTP redirects!
        req.setAttribute(QNetworkRequest::RedirectPolicyAttribute, QNetworkRequest::ManualRedirectPolicy);
        req.setTransferTimeout(15000);

        // F6: Bypass system proxy on loopback endpoints (matches Python _build_safe_opener ProxyHandler({})).
        QNetworkAccessManager* directNam = m_nam;
        QNetworkAccessManager* loopbackNam = nullptr;
        if (isLoopbackHostUrl(statusUrl) && m_nam && m_nam->metaObject() == &QNetworkAccessManager::staticMetaObject) {
            loopbackNam = new QNetworkAccessManager(this);
            loopbackNam->setProxy(QNetworkProxy::NoProxy);
            directNam = loopbackNam;
        }
        QNetworkReply* reply = directNam->get(req);
        if (loopbackNam) {
            connect(reply, &QObject::destroyed, loopbackNam, &QObject::deleteLater);
        }
        m_omrProviderReply = reply;
        connect(reply, &QNetworkReply::finished, this, [this, reply, resolved, refreshSeq, attempt, runAttempt]() {
            if (m_omrProviderReply == reply) m_omrProviderReply = nullptr;
            const QByteArray raw = reply->readAll();
            const auto netErr = reply->error();
            const int httpStatus = reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
            reply->deleteLater();

            if (refreshSeq != m_omrRefreshSeq || m_omrLicenseBusy) {
                if (refreshSeq == m_omrRefreshSeq) m_omrProviderRefreshing = false;
                return;
            }

            const bool isTransientHttp = (httpStatus == 502 || httpStatus == 503 || httpStatus == 504);
            const bool isTransientNet = (httpStatus == 0
                && (netErr == QNetworkReply::TimeoutError
                    || netErr == QNetworkReply::OperationCanceledError
                    || netErr == QNetworkReply::RemoteHostClosedError
                    || netErr == QNetworkReply::TemporaryNetworkFailureError
                    || netErr == QNetworkReply::NetworkSessionFailedError
                    || netErr == QNetworkReply::UnknownNetworkError));
            if (attempt == 0 && (isTransientHttp || isTransientNet)) {
                QPointer<GracefulMelodyController> self(this);
                QTimer::singleShot(800, this, [self, runAttempt]() {
                    if (self) (*runAttempt)(1);
                });
                return;
            }

            m_omrProviderRefreshing = false;
            QVariantMap st {
                { QStringLiteral("configured"), true },
                { QStringLiteral("reachable"), false },
                { QStringLiteral("endpoint"), resolved.redactedEndpoint },
                { QStringLiteral("has_license_key"), !resolved.licenseKey.isEmpty() },
                { QStringLiteral("masked_key"), maskOmrLicenseKey(resolved.licenseKey) },
                { QStringLiteral("client_id"), resolved.clientId },
                { QStringLiteral("valid"), false },
                { QStringLiteral("mode"), QStringLiteral("offline") },
                { QStringLiteral("trial_used"), 0 },
                { QStringLiteral("trial_limit"), 3 },
                { QStringLiteral("trial_remaining"), 3 },
                { QStringLiteral("trial_max_pages"), 10 },
                { QStringLiteral("plans"), defaultOmrPlansList() },
                { QStringLiteral("cached"), false },
            };

            const QJsonDocument doc = QJsonDocument::fromJson(raw);
            if (netErr == QNetworkReply::NoError && httpStatus >= 200 && httpStatus < 300 && doc.isObject()) {
                const QJsonObject data = doc.object();
                st[QStringLiteral("reachable")] = true;
                st[QStringLiteral("valid")] = data.value(QStringLiteral("valid")).toBool(false);
                const QString mStr = data.value(QStringLiteral("mode")).toString();
                st[QStringLiteral("mode")] = mStr.isEmpty() ? QStringLiteral("trial") : mStr;
                if (!data.value(QStringLiteral("plan")).isNull() && !data.value(QStringLiteral("plan")).isUndefined()) {
                    st[QStringLiteral("plan")] = data.value(QStringLiteral("plan")).toVariant();
                }
                st[QStringLiteral("plan_label_zh")] = data.value(QStringLiteral("plan_label_zh")).toString();
                st[QStringLiteral("plan_label_en")] = data.value(QStringLiteral("plan_label_en")).toString();
                st[QStringLiteral("trial_used")] = data.value(QStringLiteral("trial_used")).toInt(0);
                st[QStringLiteral("trial_limit")] = data.value(QStringLiteral("trial_limit")).toInt(3);
                st[QStringLiteral("trial_remaining")] = data.value(QStringLiteral("trial_remaining")).toInt(0);
                st[QStringLiteral("trial_max_pages")] = data.value(QStringLiteral("trial_max_pages")).toInt(10);
                st[QStringLiteral("bound_devices")] = data.value(QStringLiteral("bound_devices")).toInt(0);
                st[QStringLiteral("max_devices")] = data.value(QStringLiteral("max_devices")).toInt(0);
                st[QStringLiteral("daily_pages_used")] = data.value(QStringLiteral("daily_pages_used")).toInt(0);
                st[QStringLiteral("daily_pages_limit")] = data.value(QStringLiteral("daily_pages_limit")).toInt(0);
                if (!data.value(QStringLiteral("expires_at")).isNull() && !data.value(QStringLiteral("expires_at")).isUndefined()) {
                    st[QStringLiteral("expires_at")] = data.value(QStringLiteral("expires_at")).toVariant();
                }
                if (!data.value(QStringLiteral("remaining_days")).isNull() && !data.value(QStringLiteral("remaining_days")).isUndefined()) {
                    st[QStringLiteral("remaining_days")] = data.value(QStringLiteral("remaining_days")).toVariant();
                }
                const QVariantList plans = data.value(QStringLiteral("plans")).toArray().toVariantList();
                if (!plans.isEmpty()) st[QStringLiteral("plans")] = plans;
                st[QStringLiteral("message")] = data.value(QStringLiteral("message")).toString();
                saveOmrStatusCache(st, resolved);
            } else if (httpStatus >= 400) {
                st[QStringLiteral("reachable")] = true;
                st[QStringLiteral("mode")] = QStringLiteral("error");
                const QString srvDetail = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString().trimmed() : QString();
                st[QStringLiteral("message")] = srvDetail.isEmpty()
                    ? QStringLiteral("HTTP %1").arg(httpStatus)
                    : srvDetail;
                if (httpStatus < 500) clearOmrStatusCache();
            } else {
                st[QStringLiteral("reachable")] = false;
                st[QStringLiteral("mode")] = QStringLiteral("offline");
                st[QStringLiteral("message")] = (netErr == QNetworkReply::TimeoutError || netErr == QNetworkReply::OperationCanceledError)
                    ? trText(QStringLiteral("云端引擎正在唤醒或网络较慢，请稍后点击「刷新额度」重试；也可改用下方离线 HOMR。"),
                             QStringLiteral("Cloud engine is waking or network is slow. Click Refresh shortly, or use offline HOMR."))
                    : trText(QStringLiteral("暂时无法连接云端服务，请检查网络后点击「刷新额度」重试。"),
                             QStringLiteral("Unable to reach cloud service. Check your network and click Refresh."));
            }

            m_omrProviderStatus = st;
            m_externalOmrReady = true;
            emit extensionsStateChanged();
            broadcastStateToAllInstances(this);
        });
    };
    (*runAttempt)(0);
}

void GracefulMelodyController::warmupOmrProvider()
{
    const auto& ss = sharedSidecar();
    if (m_sidecarBusy || !m_externalOmrReady || !m_nam
        || !ss.proc || ss.proc->state() != QProcess::Running || ss.session.isEmpty()) {
        return;
    }
    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/omr/provider/warmup")));
    req.setHeader(QNetworkRequest::ContentTypeHeader, QStringLiteral("application/json"));
    req.setTransferTimeout(5000);
    QNetworkReply* reply = m_nam->post(req, QByteArrayLiteral("{}"));
    connect(reply, &QNetworkReply::finished, reply, &QObject::deleteLater);
}

void GracefulMelodyController::activateOmrLicense(const QString& endpoint, const QString& licenseKey)
{
    if (m_sidecarBusy) return;
    // D5/D2-4/D3-2: Stop pending billing polls & cross-window refreshes before mutating license state
    cancelOmrPurchase();
    cancelAllOmrRefreshes();
    const int reqSeq = ++m_omrProviderReqSeq;
    m_omrLicenseBusy = true;
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = licenseKey.trimmed().isEmpty()
        ? (trText(QStringLiteral("正在连接 GracefulOMR Pro 服务并检查免费试用额度…"), QStringLiteral("Connecting to GracefulOMR Pro server…")))
        : (trText(QStringLiteral("正在激活 GracefulOMR Pro 密钥…"), QStringLiteral("Activating GracefulOMR Pro license key…")));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QPointer<GracefulMelodyController> self(this);
    QString err;
    if (!ensureSidecarRunning(&err)) {
        if (!self) return;
        if (reqSeq != m_omrProviderReqSeq) return;
        m_omrLicenseBusy = false;
        m_sidecarBusy = false;
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!self) return;
    if (reqSeq != m_omrProviderReqSeq) return;

    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto addField = [multiPart](const QString& name, const QString& value) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(name));
        p.setBody(value.toUtf8());
        multiPart->append(p);
    };
    addField(QStringLiteral("endpoint"), endpoint.trimmed());
    addField(QStringLiteral("license_key"), licenseKey.trimmed());

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/omr/provider/activate")));
    req.setTransferTimeout(65000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    m_omrLicenseReply = reply;

    connect(reply, &QNetworkReply::finished, this, [this, reply, reqSeq]() {
        if (m_omrLicenseReply == reply) m_omrLicenseReply = nullptr;
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        reply->deleteLater();
        if (reqSeq != m_omrProviderReqSeq) return;
        m_omrLicenseBusy = false;
        m_sidecarBusy = false;

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarError = doc.isObject()
                ? doc.object().value(QStringLiteral("detail")).toString(errText)
                : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QVariantMap st = doc.object().toVariantMap();
        const bool isConfigured = st.value(QStringLiteral("configured")).toBool();
        m_omrProviderStatus = st;
        saveOmrStatusCache(st, resolveActiveOmrProvider(false));
        m_lastPurchasedKey.clear();
        m_lastPurchasedActivated = false;
        m_externalOmrReady = isConfigured || hasCliExternalOmr();
        m_sidecarError.clear();
        const QString statusMsg = st.value(QStringLiteral("message")).toString().trimmed();
        m_sidecarMessage = statusMsg.isEmpty()
            ? (trText(QStringLiteral("GracefulOMR Pro 状态已更新"), QStringLiteral("GracefulOMR Pro status updated")))
            : statusMsg;
        emit extensionsStateChanged();
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
    });
}

void GracefulMelodyController::clearOmrLicense()
{
    if (m_sidecarBusy) return;
    // D5/D2-4/D3-2: Cancel any active checkout polling & cross-window refreshes before clearing license state
    cancelOmrPurchase();
    cancelAllOmrRefreshes();
    const int reqSeq = ++m_omrProviderReqSeq;
    m_omrLicenseBusy = true;
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在清除本地保存的密钥…"), QStringLiteral("Clearing saved license key…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QPointer<GracefulMelodyController> self(this);
    QString err;
    if (!ensureSidecarRunning(&err)) {
        if (!self) return;
        if (reqSeq != m_omrProviderReqSeq) return;
        m_omrLicenseBusy = false;
        m_sidecarBusy = false;
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!self) return;
    if (reqSeq != m_omrProviderReqSeq) return;

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/omr/provider/clear-key")));
    req.setTransferTimeout(38000);
    QNetworkReply* reply = m_nam->post(req, QByteArray());
    m_omrLicenseReply = reply;
    connect(reply, &QNetworkReply::finished, this, [this, reply, reqSeq]() {
        if (m_omrLicenseReply == reply) m_omrLicenseReply = nullptr;
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        reply->deleteLater();
        if (reqSeq != m_omrProviderReqSeq) return;
        m_omrLicenseBusy = false;
        m_sidecarBusy = false;
        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
        } else {
            clearOmrStatusCache();
            const QVariantMap st = doc.object().toVariantMap();
            m_omrProviderStatus = st;
            m_lastPurchasedKey.clear();
            m_lastPurchasedActivated = false;
            m_externalOmrReady = st.value(QStringLiteral("configured")).toBool() || hasCliExternalOmr();
            m_sidecarError.clear();
            m_sidecarMessage = trText(QStringLiteral("已清除本地密钥"), QStringLiteral("Saved license key cleared"));
            emit extensionsStateChanged();
        }
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
    });
}

void GracefulMelodyController::copyTextToClipboard(const QString& text)
{
    if (text.trimmed().isEmpty()) return;
    if (auto* cb = QGuiApplication::clipboard()) {
        cb->setText(text.trimmed());
        setStatusBanner(trText(QStringLiteral("已复制到剪贴板"), QStringLiteral("Copied to clipboard")));
    }
}

void GracefulMelodyController::refreshOmrBillingChannels()
{
    const int refreshSeq = m_omrRefreshSeq;
    QPointer<GracefulMelodyController> self(this);
    QString err;
    if (!ensureSidecarRunning(&err) || !self) return;
    if (refreshSeq != m_omrRefreshSeq) return;
    if (m_billingChannelsReply) {
        m_billingChannelsReply->disconnect(this);
        m_billingChannelsReply->abort();
        m_billingChannelsReply->deleteLater();
        m_billingChannelsReply = nullptr;
    }
    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/omr/billing/channels")));
    req.setTransferTimeout(12000);
    QNetworkReply* reply = m_nam->get(req);
    m_billingChannelsReply = reply;
    connect(reply, &QNetworkReply::finished, this, [this, reply, refreshSeq]() {
        if (m_billingChannelsReply == reply) m_billingChannelsReply = nullptr;
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        reply->deleteLater();
        if (refreshSeq != m_omrRefreshSeq) return;
        if (netErr != QNetworkReply::NoError) return;
        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (!doc.isObject()) return;
        const QJsonObject obj = doc.object();
        const QVariantList chans = obj.value(QStringLiteral("channels")).toArray().toVariantList();
        if (!chans.isEmpty()) {
            m_omrBillingChannels = chans;
            emit extensionsStateChanged();
            broadcastStateToAllInstances(this);
        }
    });
}

void GracefulMelodyController::cancelOmrPurchase()
{
    // D1/D3/D2-1: Cancel orders/timers/replies across ALL windows and emit directly on every mutated window
    QList<QPointer<GracefulMelodyController>> allInsts;
    for (auto* item : activeInstances()) allInsts.append(item);
    bool anyOrderCreateAborted = false;
    for (auto inst : allInsts) {
        if (!inst) continue;
        if (inst->m_billingCreatingOrder) anyOrderCreateAborted = true;
    }
    bool anyDropBlock = false;
    for (auto inst : allInsts) {
        if (!inst) continue;
        bool instExtChanged = false;
        bool instScChanged = false;
        ++inst->m_billingReqSeq;
        inst->m_billingPollPending = false;
        inst->m_billingPollErrors = 0;
        if (inst->m_billingPollTimer) {
            inst->m_billingPollTimer->stop();
        }
        if (inst->m_billingOrderReply) {
            inst->m_billingOrderReply->disconnect(inst);
            inst->m_billingOrderReply->abort();
            inst->m_billingOrderReply->deleteLater();
            inst->m_billingOrderReply = nullptr;
        }
        if (inst->m_billingCreatingOrder) {
            inst->m_billingCreatingOrder = false;
        }
        if (anyOrderCreateAborted && inst->m_sidecarBusy) {
            inst->m_sidecarBusy = false;
            instScChanged = true;
        }
        if (inst->m_billingPollReply) {
            inst->m_billingPollReply->disconnect(inst);
            inst->m_billingPollReply->abort();
            inst->m_billingPollReply->deleteLater();
            inst->m_billingPollReply = nullptr;
        }
        inst->m_activeOrderId.clear();
        inst->m_activeOrderToken.clear();
        inst->m_activeOrderEndpoint.clear();
        if (!inst->m_activeBillingOrder.isEmpty()) {
            inst->m_activeBillingOrder.clear();
            instExtChanged = true;
        }
        if (inst->m_sidecarBusy || inst->m_showAboutModal || inst->m_showExtensionsModal || inst->m_showOnboardingModal) anyDropBlock = true;
        if (instExtChanged) emit inst->extensionsStateChanged();
        if (instScChanged) emit inst->sidecarStateChanged();
    }
    if (qApp) qApp->setProperty("gmBlockFileDrop", anyDropBlock);
}

void GracefulMelodyController::startOmrPurchase(const QString& plan, const QString& channel,
                                                const QString& currency, const QString& endpoint)
{
    if (m_sidecarBusy) return;
    cancelOmrPurchase();
    const int reqSeq = ++m_billingReqSeq;

    m_billingCreatingOrder = true;
    m_billingPollErrors = 0;
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_lastPurchasedKey.clear();
    m_lastPurchasedActivated = false;
    m_sidecarMessage = trText(QStringLiteral("正在创建官方支付订单…"), QStringLiteral("Creating checkout order…"));
    emit sidecarStateChanged();
    emit extensionsStateChanged();
    broadcastStateToAllInstances(this);

    QPointer<GracefulMelodyController> self(this);
    QString err;
    if (!ensureSidecarRunning(&err)) {
        if (!self) return;
        // D2-3: Check reqSeq FIRST so a stale cancelled call never clobbers a newer op's busy lock!
        if (reqSeq != m_billingReqSeq) return;
        m_billingCreatingOrder = false;
        m_sidecarBusy = false;
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!self) return;
    if (reqSeq != m_billingReqSeq) return;

    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto addField = [multiPart](const QString& name, const QString& value) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(name));
        p.setBody(value.toUtf8());
        multiPart->append(p);
    };
    addField(QStringLiteral("plan"), plan.trimmed().toLower());
    addField(QStringLiteral("channel"), channel.trimmed().toLower());
    addField(QStringLiteral("currency"), currency.trimmed().toUpper());
    addField(QStringLiteral("endpoint"), endpoint.trimmed());

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/omr/billing/orders")));
    req.setTransferTimeout(20000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    m_billingOrderReply = reply;

    connect(reply, &QNetworkReply::finished, this, [this, reply, reqSeq]() {
        if (m_billingOrderReply == reply) m_billingOrderReply = nullptr;
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        reply->deleteLater();
        // D2-3: Check reqSeq FIRST before resetting m_billingCreatingOrder / m_sidecarBusy!
        if (reqSeq != m_billingReqSeq) return;
        m_billingCreatingOrder = false;
        m_sidecarBusy = false;

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarError = doc.isObject()
                ? doc.object().value(QStringLiteral("detail")).toString(errText)
                : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QString oid = obj.value(QStringLiteral("order_id")).toString().trimmed();
        const QString otok = obj.value(QStringLiteral("order_token")).toString().trimmed();
        const QString checkoutUrl = obj.value(QStringLiteral("checkout_url")).toString().trimmed();
        const QString qrPngB64 = obj.value(QStringLiteral("qr_png_base64")).toString().trimmed();
        // D7: Reject empty-both payment responses cleanly instead of starting a dead polling loop
        if (oid.isEmpty() || otok.isEmpty() || (checkoutUrl.isEmpty() && qrPngB64.isEmpty())) {
            m_sidecarError = trText(QStringLiteral("支付服务未返回有效支付链接或二维码"), QStringLiteral("Invalid checkout response"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }

        // Keep order_token strictly in private C++ state (never exposed in QML property map)
        m_activeOrderId = oid;
        m_activeOrderToken = otok;
        m_activeOrderEndpoint = obj.value(QStringLiteral("endpoint")).toString().trimmed();
        m_billingPollErrors = 0;

        QVariantMap viewOrder;
        viewOrder[QStringLiteral("order_id")] = oid;
        viewOrder[QStringLiteral("plan")] = obj.value(QStringLiteral("plan")).toString();
        viewOrder[QStringLiteral("plan_label_zh")] = obj.value(QStringLiteral("plan_label_zh")).toString();
        viewOrder[QStringLiteral("plan_label_en")] = obj.value(QStringLiteral("plan_label_en")).toString();
        viewOrder[QStringLiteral("channel")] = obj.value(QStringLiteral("channel")).toString();
        viewOrder[QStringLiteral("currency")] = obj.value(QStringLiteral("currency")).toString();
        viewOrder[QStringLiteral("amount_display")] = obj.value(QStringLiteral("amount_display")).toString();
        viewOrder[QStringLiteral("status")] = obj.value(QStringLiteral("status")).toString(QStringLiteral("pending"));
        viewOrder[QStringLiteral("checkout_url")] = checkoutUrl;
        viewOrder[QStringLiteral("qr_png_base64")] = qrPngB64;
        viewOrder[QStringLiteral("expires_at")] = obj.value(QStringLiteral("expires_at")).toString();
        m_activeBillingOrder = viewOrder;
        m_sidecarError.clear();
        m_sidecarMessage = !qrPngB64.isEmpty()
            ? (trText(QStringLiteral("请扫码支付，完成后 3 秒内自动激活 GracefulOMR Pro"), QStringLiteral("Scan QR to pay; auto-activates within 3 seconds")))
            : (trText(QStringLiteral("已在浏览器打开收银台，支付完成后将自动激活"), QStringLiteral("Checkout opened in browser; auto-activates upon payment")));

        emit extensionsStateChanged();
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);

        if (qrPngB64.isEmpty() && !checkoutUrl.isEmpty() && !qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
            openExternalUrl(checkoutUrl);
        }

        if (!m_billingPollTimer) {
            m_billingPollTimer = new QTimer(this);
            m_billingPollTimer->setInterval(2500);
            connect(m_billingPollTimer, &QTimer::timeout, this, &GracefulMelodyController::pollActiveBillingOrder);
        }
        m_billingPollTimer->start();
    });
}

void GracefulMelodyController::pollActiveBillingOrder()
{
    if (m_billingPollPending || m_activeOrderId.isEmpty() || m_activeOrderToken.isEmpty()) return;
    // D2: Lock m_billingPollPending & capture reqSeq BEFORE ensureSidecarRunning()'s nested event loop
    m_billingPollPending = true;
    const int reqSeq = m_billingReqSeq;
    QPointer<GracefulMelodyController> self(this);

    QString err;
    if (!ensureSidecarRunning(&err)) {
        if (!self) return;
        // D2-3/D2-7: Check reqSeq FIRST, and count persistent sidecar failures toward stopping the poll timer!
        if (reqSeq != m_billingReqSeq) return;
        m_billingPollPending = false;
        if (!m_downloadingExtension) {
            ++m_billingPollErrors;
            if (m_billingPollErrors >= 6) {
                if (m_billingPollTimer) m_billingPollTimer->stop();
                m_activeOrderId.clear();
                m_activeOrderToken.clear();
                m_activeOrderEndpoint.clear();
                m_activeBillingOrder.clear();
                m_billingPollErrors = 0;
                m_sidecarError = err.isEmpty()
                    ? (trText(QStringLiteral("本地服务暂不可用，请点击「刷新额度」重试。"), QStringLiteral("Local service unavailable. Click Refresh to retry.")))
                    : err;
                emit extensionsStateChanged();
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
            }
        }
        return;
    }
    if (!self) return;
    if (reqSeq != m_billingReqSeq) return;
    if (m_activeOrderId.isEmpty() || m_activeOrderToken.isEmpty()) {
        m_billingPollPending = false;
        return;
    }
    if (m_billingPollReply) {
        m_billingPollReply->disconnect(this);
        m_billingPollReply->abort();
        m_billingPollReply->deleteLater();
        m_billingPollReply = nullptr;
    }

    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto addField = [multiPart](const QString& name, const QString& value) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(name));
        p.setBody(value.toUtf8());
        multiPart->append(p);
    };
    addField(QStringLiteral("order_id"), m_activeOrderId);
    addField(QStringLiteral("order_token"), m_activeOrderToken);
    addField(QStringLiteral("endpoint"), m_activeOrderEndpoint);

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/omr/billing/orders/poll")));
    // D4: Timeout >= 35s to cover sequential status + claim + provider-status hops cleanly
    req.setTransferTimeout(35000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    m_billingPollReply = reply;

    connect(reply, &QNetworkReply::finished, this, [this, reply, reqSeq]() {
        if (m_billingPollReply == reply) m_billingPollReply = nullptr;
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const int httpStatus = reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
        const QString errText = reply->errorString();
        reply->deleteLater();
        // D2-3: Check reqSeq FIRST so stale reply never unlocks a newer poll!
        if (reqSeq != m_billingReqSeq) return;
        m_billingPollPending = false;

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            // D6: Fail fast on fatal HTTP 4xx or stop after 6 consecutive transient errors with honest feedback
            const bool fatal4xx = (httpStatus == 400 || httpStatus == 401 || httpStatus == 403
                                   || httpStatus == 404 || httpStatus == 409 || httpStatus == 410);
            ++m_billingPollErrors;
            if (fatal4xx || m_billingPollErrors >= 6) {
                if (m_billingPollTimer) m_billingPollTimer->stop();
                m_activeOrderId.clear();
                m_activeOrderToken.clear();
                m_activeOrderEndpoint.clear();
                m_activeBillingOrder.clear();
                m_billingPollErrors = 0;
                const QString detail = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString() : QString();
                m_sidecarError = detail.isEmpty()
                    ? (trText(QStringLiteral("查询订单状态失败，请点击「刷新额度」或重试：%1"), QStringLiteral("Order status check failed: %1")).arg(errText))
                    : detail;
                emit extensionsStateChanged();
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
            }
            return;
        }

        m_billingPollErrors = 0;
        const QJsonObject obj = doc.object();
        const QString status = obj.value(QStringLiteral("status")).toString();
        const QString rawKey = obj.value(QStringLiteral("license_key")).toString().trimmed();

        // D4/D2-5/D3-2/D3-3: Only report auto-activation succeeded when server+client verified THIS key is active
        if (obj.value(QStringLiteral("activated")).toBool() && !rawKey.isEmpty()) {
            cancelAllOmrRefreshes();
            if (m_billingPollTimer) m_billingPollTimer->stop();
            m_activeOrderId.clear();
            m_activeOrderToken.clear();
            m_activeOrderEndpoint.clear();
            m_activeBillingOrder.clear();
            m_lastPurchasedKey = rawKey;
            m_lastPurchasedActivated = true;
            QVariantMap pst = obj.value(QStringLiteral("provider_status")).toObject().toVariantMap();
            if (!pst.isEmpty()) {
                pst[QStringLiteral("cached")] = false;
                m_omrProviderStatus = pst;
                saveOmrStatusCache(pst, resolveActiveOmrProvider(false));
                m_externalOmrReady = pst.value(QStringLiteral("configured")).toBool() || hasCliExternalOmr();
            }
            m_sidecarError.clear();
            m_sidecarMessage = trText(QStringLiteral("支付成功！已自动激活 GracefulOMR Pro，现可直接开始识谱。"), QStringLiteral("Payment confirmed! GracefulOMR Pro has been activated automatically."));
            emit extensionsStateChanged();
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (obj.value(QStringLiteral("claimed")).toBool()) {
            cancelAllOmrRefreshes();
            if (m_billingPollTimer) m_billingPollTimer->stop();
            m_activeOrderId.clear();
            m_activeOrderToken.clear();
            m_activeOrderEndpoint.clear();
            m_activeBillingOrder.clear();
            if (!rawKey.isEmpty()) {
                m_lastPurchasedKey = rawKey;
            }
            m_lastPurchasedActivated = false;
            QVariantMap pst = obj.value(QStringLiteral("provider_status")).toObject().toVariantMap();
            if (!pst.isEmpty()) {
                pst[QStringLiteral("cached")] = false;
                m_omrProviderStatus = pst;
                saveOmrStatusCache(pst, resolveActiveOmrProvider(false));
                m_externalOmrReady = pst.value(QStringLiteral("configured")).toBool() || hasCliExternalOmr();
            }
            m_sidecarError.clear();
            m_sidecarMessage = !rawKey.isEmpty()
                ? (trText(QStringLiteral("密钥已领取并保存，但尚未验证在线激活状态；请复制密钥备用并点击「刷新额度」。"), QStringLiteral("Key claimed & saved, awaiting online verification; copy your key and click Refresh.")))
                : (trText(QStringLiteral("该订单已完成领取；若本机尚未显示激活，请点击「刷新额度」或输入已保存密钥。"), QStringLiteral("Order already claimed; click Refresh or enter your saved license key.")));
            emit extensionsStateChanged();
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (status == QStringLiteral("expired") || status == QStringLiteral("failed") || status == QStringLiteral("refunded")) {
            if (m_billingPollTimer) m_billingPollTimer->stop();
            m_activeOrderId.clear();
            m_activeOrderToken.clear();
            m_activeOrderEndpoint.clear();
            m_activeBillingOrder.clear();
            m_sidecarMessage = (status == QStringLiteral("expired"))
                ? (trText(QStringLiteral("支付订单已超时，请重新下单"), QStringLiteral("Checkout order expired")))
                : (trText(QStringLiteral("支付未完成，请重试"), QStringLiteral("Payment did not complete")));
            emit extensionsStateChanged();
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        }
    });
}

void GracefulMelodyController::installExtensionPack(const QString& packId)
{
    if (m_downloadingExtension || m_sidecarBusy) return;
    m_downloadingExtension = true;
    m_extCancelRequested = false;
    m_activeExtensionId = packId;
    m_extensionProgress = {
        { QStringLiteral("state"), QStringLiteral("resolving") },
        { QStringLiteral("percent"), 0.0 },
        { QStringLiteral("message"), trText(QStringLiteral("正在从 GitHub 获取扩展包元数据…"), QStringLiteral("Resolving extension pack from GitHub…")) },
    };
    emit extensionsStateChanged();
    broadcastStateToAllInstances(this);
    fetchExtensionManifestAndInstall(packId);
}

void GracefulMelodyController::fetchExtensionManifestAndInstall(const QString& packId)
{
    QString prefix;
    QString installDir;
    for (const QVariant& v : m_extensionPacks) {
        const QVariantMap m = v.toMap();
        if (m.value(QStringLiteral("id")).toString() == packId) {
            prefix = m.value(QStringLiteral("assetPrefix")).toString();
            installDir = m.value(QStringLiteral("installDir")).toString();
            break;
        }
    }
    if (prefix.isEmpty()) {
        m_downloadingExtension = false;
        m_activeExtensionId.clear();
        emit extensionsStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    QNetworkRequest req{ QUrl(QString::fromLatin1(GITHUB_EXTENSIONS_API)) };
    req.setRawHeader("Accept", "application/vnd.github+json");
    req.setRawHeader("User-Agent", appUserAgent());
    req.setTransferTimeout(15000);
    m_extManifestReply = m_nam->get(req);
    QNetworkReply* reply = m_extManifestReply;
    connect(reply, &QNetworkReply::finished, this, [this, reply, packId, prefix, installDir]() {
        if (m_extManifestReply == reply) {
            m_extManifestReply = nullptr;
        }
        const QByteArray raw = reply->readAll();
        const auto err = reply->error();
        reply->deleteLater();

        if (m_extCancelRequested || err == QNetworkReply::OperationCanceledError) {
            m_downloadingExtension = false;
            m_activeExtensionId.clear();
            m_extensionProgress = {
                { QStringLiteral("state"), QStringLiteral("cancelled") },
                { QStringLiteral("message"), trText(QStringLiteral("已取消扩展包下载"), QStringLiteral("Extension download cancelled")) },
            };
            emit extensionsStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }

        if (err != QNetworkReply::NoError) {
            // Rate-limit-proof fallback: GitHub Releases direct CDN URLs have ZERO API rate limit!
            const QString directZip = QStringLiteral("https://github.com/swy2018/graceful-melody-site/releases/download/extensions-v1/%1-v1.zip").arg(prefix);
            const QString directSha = directZip + QStringLiteral(".sha256");
            startExtensionDownloadUrl(packId, directZip, directSha, 0, installDir, true);
            return;
        }

        const QJsonObject rel = QJsonDocument::fromJson(raw).object();
        QString assetUrl;
        QString shaUrl;
        qint64 assetSize = 0;
        for (const QJsonValue& av : rel.value(QStringLiteral("assets")).toArray()) {
            const QJsonObject a = av.toObject();
            const QString n = a.value(QStringLiteral("name")).toString();
            if (n.startsWith(prefix, Qt::CaseInsensitive) && n.endsWith(QStringLiteral(".zip"), Qt::CaseInsensitive)) {
                assetUrl = a.value(QStringLiteral("browser_download_url")).toString();
                assetSize = a.value(QStringLiteral("size")).toInteger();
            } else if (n.startsWith(prefix, Qt::CaseInsensitive) && n.endsWith(QStringLiteral(".sha256"), Qt::CaseInsensitive)) {
                shaUrl = a.value(QStringLiteral("browser_download_url")).toString();
            }
        }
        if (assetUrl.isEmpty() || shaUrl.isEmpty() || shaUrl != assetUrl + QStringLiteral(".sha256")) {
            m_downloadingExtension = false;
            m_activeExtensionId.clear();
            m_extensionProgress = {
                { QStringLiteral("state"), QStringLiteral("error") },
                { QStringLiteral("error"), trText(QStringLiteral("扩展包尚未发布到 extensions-v1"), QStringLiteral("Extension asset not found in extensions-v1")) },
            };
            emit extensionsStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        startExtensionDownloadUrl(packId, assetUrl, shaUrl, assetSize, installDir, true);
    });
}

void GracefulMelodyController::startExtensionDownloadUrl(const QString& packId, const QString& urlStr, const QString& sha256Url,
                                                         qint64 expectedSize, const QString& installDir, bool isZip)
{
    const QString cacheDir = userDataRoot() + QStringLiteral("/ext_cache");
    QDir().mkpath(cacheDir);
    m_extDownloadPath = cacheDir + "/" + packId + "_" + QUuid::createUuid().toString(QUuid::Id128)
                        + (isZip ? QStringLiteral(".zip") : QStringLiteral(".bin"));

    if (m_extFile) {
        m_extFile->close();
        delete m_extFile;
    }
    m_extFile = new QFile(m_extDownloadPath, this);
    if (!m_extFile->open(QIODevice::WriteOnly | QIODevice::NewOnly)) {
        m_downloadingExtension = false;
        m_activeExtensionId.clear();
        m_extensionProgress = { { QStringLiteral("state"), QStringLiteral("error") }, { QStringLiteral("error"), QStringLiteral("Cannot write cache file") } };
        emit extensionsStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    m_extTimer.start();
    QNetworkRequest req{ QUrl(urlStr) };
    req.setRawHeader("User-Agent", appUserAgent());
    req.setAttribute(QNetworkRequest::RedirectPolicyAttribute, QNetworkRequest::NoLessSafeRedirectPolicy);
    req.setTransferTimeout(120000);
    m_extReply = m_nam->get(req);

    connect(m_extReply, &QNetworkReply::readyRead, this, [this]() {
        if (m_extFile && m_extReply) {
            const auto bytes = m_extReply->readAll();
            if (m_extFile->write(bytes) != bytes.size()) {
                m_extFile->setProperty("writeFailed", true);
                m_extReply->abort();
            }
        }
    });

    connect(m_extReply, &QNetworkReply::downloadProgress, this, [this, expectedSize](qint64 recvd, qint64 total) {
        const double sec = std::max(0.1, m_extTimer.elapsed() / 1000.0);
        const double dlMb = recvd / (1024.0 * 1024.0);
        const double totMb = (total > 0 ? total : expectedSize) / (1024.0 * 1024.0);
        const double pct = (totMb > 0.01) ? std::min(100.0, (dlMb / totMb) * 100.0) : 0.0;
        m_extensionProgress = {
            { QStringLiteral("state"), QStringLiteral("downloading") },
            { QStringLiteral("percent"), pct },
            { QStringLiteral("downloadedMb"), dlMb },
            { QStringLiteral("totalMb"), totMb },
            { QStringLiteral("speedMbps"), dlMb / sec },
        };
        emit extensionsStateChanged();
        broadcastStateToAllInstances(this);
    });

    connect(m_extReply, &QNetworkReply::finished, this, [this, packId, sha256Url, installDir, expectedSize]() {
        auto* reply = m_extReply;
        m_extReply = nullptr;
        bool storageError = !m_extFile;
        if (m_extFile) {
            storageError = m_extFile->property("writeFailed").toBool();
            if (reply && reply->isOpen() && !storageError) {
                const auto tail = reply->readAll();
                storageError = m_extFile->write(tail) != tail.size();
            }
            if (!m_extFile->flush()) storageError = true;
            m_extFile->close();
            delete m_extFile;
            m_extFile = nullptr;
        }
        const auto err = reply ? reply->error() : QNetworkReply::OperationCanceledError;
        const QString errStr = reply ? reply->errorString() : QString();
        if (reply) reply->deleteLater();

        if (storageError || (err == QNetworkReply::NoError && !m_extCancelRequested
                             && (QFileInfo(m_extDownloadPath).size() <= 0
                                 || (expectedSize > 0 && QFileInfo(m_extDownloadPath).size() != expectedSize)))) {
            m_downloadingExtension = false;
            m_activeExtensionId.clear();
            QFile::remove(m_extDownloadPath);
            m_extensionProgress = {
                { "state", "error" },
                { "error", trText(QStringLiteral("扩展包写入失败或大小不符，请检查磁盘空间并重试"), QStringLiteral("Write failed or size mismatch. Check disk space and retry.")) }
            };
            emit extensionsStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (err != QNetworkReply::NoError || m_extCancelRequested) {
            m_downloadingExtension = false;
            m_activeExtensionId.clear();
            QFile::remove(m_extDownloadPath);
            m_extensionProgress = {
                { QStringLiteral("state"), (err == QNetworkReply::OperationCanceledError || m_extCancelRequested) ? QStringLiteral("cancelled") : QStringLiteral("error") },
                { QStringLiteral("error"), errStr },
                { QStringLiteral("message"), trText(QStringLiteral("已取消扩展包下载"), QStringLiteral("Download cancelled")) },
            };
            emit extensionsStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }

        auto extractAndFinish = [this, packId, installDir]() {
            m_extensionProgress[QStringLiteral("state")] = QStringLiteral("extracting");
            m_extensionProgress[QStringLiteral("percent")] = 100.0;
            m_extensionProgress[QStringLiteral("message")] = trText(QStringLiteral("正在校验并解压安装扩展包…"), QStringLiteral("Extracting extension pack…"));
            emit extensionsStateChanged();
            broadcastStateToAllInstances(this);

            const QString rt = findBundledRuntimeRoot();

            auto* tar = new QProcess(this);
            connect(tar, &QProcess::errorOccurred, this, [this, tar, installDir](QProcess::ProcessError perr) {
                if (perr == QProcess::FailedToStart) {
                    tar->deleteLater();
                    QFile::remove(m_extDownloadPath);
                    m_downloadingExtension = false;
                    m_activeExtensionId.clear();
                    m_extensionProgress = {
                        { QStringLiteral("state"), QStringLiteral("error") },
                        { QStringLiteral("error"), trText(QStringLiteral("扩展包安装器启动失败"), QStringLiteral("Cannot start pack installer")) },
                    };
                    emit extensionsStateChanged();
                    broadcastStateToAllInstances(this);
                }
            });
            connect(tar, &QProcess::finished, this, [this, tar, packId](int code, QProcess::ExitStatus status) {
                tar->deleteLater();
                QFile::remove(m_extDownloadPath);
                m_downloadingExtension = false;
                m_activeExtensionId.clear();
                if (code == 0 && status == QProcess::NormalExit) {
                    m_extensionProgress = {
                        { QStringLiteral("state"), QStringLiteral("installed") },
                        { QStringLiteral("percent"), 100.0 },
                        { QStringLiteral("message"), trText(QStringLiteral("扩展包安装成功，已即时生效！"), QStringLiteral("Extension installed and ready!")) },
                    };
                    // Restart the shared sidecar across ALL controller instances so AUDIVERIS_EXE / GGUF take effect immediately!
                    stopSharedSidecar();
                    if (packId == QStringLiteral("orchestral_soundfont")) {
                        ensureUserSoundFontDirRegistered();
                    }
                    refreshExtensionPacks();
                    setStatusBanner(trText(QStringLiteral("扩展包安装完成，已生效"), QStringLiteral("Extension pack installed")));
                } else {
                    m_extensionProgress = {
                        { QStringLiteral("state"), QStringLiteral("error") },
                        { QStringLiteral("error"), trText(QStringLiteral("扩展包解压失败"), QStringLiteral("Extraction failed")) },
                    };
                }
                emit extensionsStateChanged();
                broadcastStateToAllInstances(this);
            });
            const QString devRoot = qEnvironmentVariable("GRACEFUL_MELODY_DEV_ROOT").trimmed();
#ifdef Q_OS_WIN
            const QString devPy = devRoot.isEmpty() ? QString() : (devRoot + QStringLiteral("/.venv/Scripts/python.exe"));
            const QString bundledPy = rt.isEmpty() ? QString() : (rt + QStringLiteral("/python/python.exe"));
#else
            const QString devPy = devRoot.isEmpty() ? QString() : (devRoot + QStringLiteral("/.venv/bin/python3"));
            const QString bundledPy = rt.isEmpty() ? QString() : (rt + QStringLiteral("/python/bin/python3"));
#endif
            const bool useDev = !devPy.isEmpty() && QFileInfo::exists(devPy)
                                && QFileInfo::exists(devRoot + QStringLiteral("/src/symscore/extension_install.py"));
            const QString pyBin = useDev ? devPy : bundledPy;
            const QString instScript = useDev
                ? (devRoot + QStringLiteral("/src/symscore/extension_install.py"))
                : (rt + QStringLiteral("/app/src/symscore/extension_install.py"));
            tar->start(pyBin, { QStringLiteral("-I"), instScript, packId, m_extDownloadPath, installDir });
        };

        if (sha256Url.isEmpty()) {
            m_downloadingExtension = false;
            m_activeExtensionId.clear();
            m_extensionProgress = { { QStringLiteral("state"), QStringLiteral("error") },
                                    { QStringLiteral("error"), QStringLiteral("Missing SHA-256") } };
            emit extensionsStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }

        m_extensionProgress[QStringLiteral("state")] = QStringLiteral("verifying");
        m_extensionProgress[QStringLiteral("message")] = trText(QStringLiteral("正在验证扩展包 SHA-256 完整性…"), QStringLiteral("Verifying SHA-256 checksum…"));
        emit extensionsStateChanged();
        broadcastStateToAllInstances(this);
        QNetworkRequest sreq{ QUrl(sha256Url) };
        sreq.setRawHeader("User-Agent", appUserAgent());
        sreq.setAttribute(QNetworkRequest::RedirectPolicyAttribute, QNetworkRequest::NoLessSafeRedirectPolicy);
        sreq.setTransferTimeout(15000);
        QNetworkReply* srep = m_nam->get(sreq);
        m_extManifestReply = srep;
        connect(srep, &QNetworkReply::finished, this, [this, srep, extractAndFinish]() {
            if (m_extManifestReply == srep) m_extManifestReply = nullptr;
            const QString shaText = srep->isOpen() ? QString::fromUtf8(srep->readAll()).trimmed() : QString();
            const auto serr = srep->error();
            srep->deleteLater();
            if (m_extCancelRequested) {
                QFile::remove(m_extDownloadPath);
                m_downloadingExtension = false;
                m_activeExtensionId.clear();
                m_extensionProgress = { { QStringLiteral("state"), QStringLiteral("cancelled") }, { QStringLiteral("message"), trText(QStringLiteral("已取消"), QStringLiteral("Cancelled")) } };
                emit extensionsStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            const QString expected = (serr == QNetworkReply::NoError && !shaText.isEmpty())
                                         ? shaText.split(QRegularExpression(QStringLiteral("\\s+"))).first().toLower()
                                         : QString();
            if (expected.size() != 64) {
                QFile::remove(m_extDownloadPath);
                m_downloadingExtension = false;
                m_activeExtensionId.clear();
                m_extensionProgress = {
                    { QStringLiteral("state"), QStringLiteral("error") },
                    { QStringLiteral("error"), trText(QStringLiteral("无法获取有效的扩展包 SHA-256 校验值，已中止安装"), QStringLiteral("Failed to fetch valid SHA-256 checksum")) },
                };
                emit extensionsStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            QFile f(m_extDownloadPath);
            QString actual;
            if (f.open(QIODevice::ReadOnly)) {
                QCryptographicHash h(QCryptographicHash::Sha256);
                h.addData(&f);
                actual = QString::fromLatin1(h.result().toHex()).toLower();
                f.close();
            }
            if (actual != expected) {
                QFile::remove(m_extDownloadPath);
                m_downloadingExtension = false;
                m_activeExtensionId.clear();
                m_extensionProgress = {
                    { QStringLiteral("state"), QStringLiteral("error") },
                    { QStringLiteral("error"), trText(QStringLiteral("扩展包 SHA-256 校验失败，已清理损坏缓存"), QStringLiteral("SHA-256 mismatch")) },
                };
                emit extensionsStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            extractAndFinish();
        });
    });
}

void GracefulMelodyController::cancelExtensionDownload()
{
    m_extCancelRequested = true;
    if (m_extManifestReply) {
        m_extManifestReply->abort();
    }
    if (m_extReply) {
        m_extReply->abort();
    }
}

bool GracefulMelodyController::uninstallExtensionPack(const QString& packId)
{
    if (m_sidecarBusy || m_downloadingExtension) return false;
    for (const QVariant& v : m_extensionPacks) {
        const QVariantMap m = v.toMap();
        if (m.value(QStringLiteral("id")).toString() == packId) {
            const QString dir = m.value(QStringLiteral("installDir")).toString();
            if (!dir.isEmpty() && QDir(dir).exists()) {
                if (!m.value(QStringLiteral("canUninstall")).toBool() || QFileInfo(dir).isSymLink()) return false;
                stopSharedSidecar();
                const bool ok = packId == QStringLiteral("orchestral_soundfont")
                                    ? QFile::remove(dir + QStringLiteral("/FluidR3Mono_GM.sf3"))
                                    : QDir(dir).removeRecursively();
                refreshExtensionPacks();
                broadcastStateToAllInstances(this);
                setStatusBanner(ok ? (trText(QStringLiteral("已卸载扩展包并释放磁盘空间"), QStringLiteral("Extension uninstalled")))
                                   : (trText(QStringLiteral("卸载扩展包失败"), QStringLiteral("Failed to uninstall extension"))));
                return ok;
            }
        }
    }
    return false;
}

void GracefulMelodyController::runJianpuToScore(const QString& jianpuText, const QString& title, int partIndex)
{
    if (m_sidecarBusy) return;
    if (jianpuText.trimmed().isEmpty()) {
        m_sidecarError = trText(QStringLiteral("请先输入简谱文本"), QStringLiteral("Enter Jianpu notation first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在将简谱转换为标准五线谱…"), QStringLiteral("Converting Jianpu to staff notation…"));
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

    QJsonObject body;
    body[QStringLiteral("text")] = jianpuText;
    body[QStringLiteral("title")] = title.trimmed().isEmpty() ? QStringLiteral("Jianpu Score") : title.trimmed();
    const QString partName = m_partsList.value(partIndex).toMap().value("name").toString().trimmed();
    body[QStringLiteral("part_name")] = partName.isEmpty() ? QStringLiteral("Violin I") : partName;

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/jianpu/to-musicxml")));
    req.setHeader(QNetworkRequest::ContentTypeHeader, QStringLiteral("application/json"));
    QNetworkReply* reply = m_nam->post(req, QJsonDocument(body).toJson(QJsonDocument::Compact));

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
        m_sidecarMessage = trText(QStringLiteral("已生成五线谱，正在画布中打开…"), QStringLiteral("Converted to staff score — opening…"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        downloadSidecarArtifactAndOpen(dlUrl, QStringLiteral("from_jianpu_%1.musicxml").arg(obj.value(QStringLiteral("job_id")).toString()), true);
    });
}

// =========================================================================
// Native C++ GitHub Releases Updater (Zero Python Needed! Streaming Progress)
// =========================================================================

void GracefulMelodyController::checkForUpdates(const QString& channel)
{
    if (m_checkingUpdate || m_downloadingUpdate) return;
    const bool allowBeta = (channel.trimmed().toLower() == QStringLiteral("beta"));
    m_checkingUpdate = true;
    m_downloadProgress.clear();
    m_updateInfo = { { QStringLiteral("channel"), allowBeta ? QStringLiteral("beta") : QStringLiteral("stable") } };
    emit updateStateChanged();
    broadcastStateToAllInstances(this);

    auto doFetch = std::make_shared<std::function<void(int)>>();
    std::weak_ptr<std::function<void(int)>> weakFetch = doFetch;
    *doFetch = [this, allowBeta, weakFetch](int attempt) {
        auto doFetch = weakFetch.lock();
        if (!doFetch) return;
        QNetworkRequest req{ QUrl(QString::fromLatin1(GITHUB_RELEASES_API)) };
        req.setRawHeader("Accept", "application/vnd.github+json");
        req.setRawHeader("User-Agent", appUserAgent());
        req.setTransferTimeout(15000);

        QNetworkReply* reply = m_nam->get(req);
        connect(reply, &QNetworkReply::finished, this, [this, reply, allowBeta, attempt, doFetch]() {
            const QByteArray raw = reply->readAll();
            const auto netErr = reply->error();
            const int httpStatus = reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
            const QString errStr = reply->errorString();
            reply->deleteLater();

            if (netErr != QNetworkReply::NoError && httpStatus != 403 && attempt < 1) {
                QTimer::singleShot(500, this, [doFetch, attempt]() { (*doFetch)(attempt + 1); });
                return;
            }

            if (netErr != QNetworkReply::NoError) {
                // The latest release redirect only covers stable releases.
                if (allowBeta) {
                    m_checkingUpdate = false;
                    m_updateInfo["error"] = errStr;
                    m_updateInfo["updateAvailable"] = false;
                    emit updateStateChanged();
                    broadcastStateToAllInstances(this);
                    return;
                }
                QNetworkRequest wreq{ QUrl(QStringLiteral("https://github.com/swy2018/graceful-melody/releases/latest")) };
                wreq.setRawHeader("User-Agent", appUserAgent());
                wreq.setAttribute(QNetworkRequest::RedirectPolicyAttribute, QNetworkRequest::NoLessSafeRedirectPolicy);
                wreq.setTransferTimeout(15000);
                QNetworkReply* wrep = m_nam->head(wreq);
                connect(wrep, &QNetworkReply::finished, this, [this, wrep, allowBeta, errStr]() {
                    const QUrl finalUrl = wrep->url();
                    const auto werr = wrep->error();
                    wrep->deleteLater();

                    m_checkingUpdate = false;
                    QVariantMap info;
                    info[QStringLiteral("currentVersion")] = QString::fromLatin1(CURRENT_APP_VERSION);
                    info[QStringLiteral("channel")] = allowBeta ? QStringLiteral("beta") : QStringLiteral("stable");
                    info[QStringLiteral("releaseUrl")] = QString::fromLatin1(GITHUB_RELEASES_WEB);

                    const QString path = finalUrl.path();
                    const int tagPos = path.indexOf(QStringLiteral("/releases/tag/"));
                    if (werr == QNetworkReply::NoError && tagPos >= 0) {
                        const QString tag = path.mid(tagPos + 14).section(QLatin1Char('/'), 0, 0).trimmed();
                        const SemVer latestVer = parseSemVer(tag);
                        const SemVer curVer = parseSemVer(QString::fromLatin1(CURRENT_APP_VERSION));
                        if (latestVer.valid && (allowBeta || latestVer.rank == 3)) {
                            const QString assetName = expectedPlatformInstallerName(tag);
                            const QString assetUrl = QStringLiteral("https://github.com/swy2018/graceful-melody/releases/download/%1/%2").arg(tag, assetName);
                            info[QStringLiteral("updateAvailable")] = (latestVer > curVer);
                            info[QStringLiteral("latestVersion")] = tag;
                            info["localAhead"] = curVer > latestVer;
                            info[QStringLiteral("releaseUrl")] = finalUrl.toString();
                            info[QStringLiteral("assetName")] = assetName;
                            info[QStringLiteral("assetUrl")] = assetUrl;
                            info[QStringLiteral("sha256Url")] = assetUrl + QStringLiteral(".sha256");
                            m_updateInfo = info;
                            emit updateStateChanged();
                            broadcastStateToAllInstances(this);
                            return;
                        }
                    }
                    info[QStringLiteral("error")] = errStr;
                    info[QStringLiteral("updateAvailable")] = false;
                    m_updateInfo = info;
                    emit updateStateChanged();
                    broadcastStateToAllInstances(this);
                });
                return;
            }

            m_checkingUpdate = false;
            QVariantMap info;
            info[QStringLiteral("currentVersion")] = QString::fromLatin1(CURRENT_APP_VERSION);
            info[QStringLiteral("channel")] = allowBeta ? QStringLiteral("beta") : QStringLiteral("stable");
            info[QStringLiteral("releaseUrl")] = QString::fromLatin1(GITHUB_RELEASES_WEB);

            const QJsonDocument doc = QJsonDocument::fromJson(raw);
            if (!doc.isArray()) {
                info[QStringLiteral("error")] = QStringLiteral("Invalid GitHub response");
                info[QStringLiteral("updateAvailable")] = false;
                m_updateInfo = info;
                emit updateStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }

            const SemVer cur = parseSemVer(QString::fromLatin1(CURRENT_APP_VERSION));
            SemVer bestVer;
            QJsonObject bestRel;

            for (const QJsonValue& rv : doc.array()) {
                const QJsonObject rel = rv.toObject();
                if (rel.value(QStringLiteral("draft")).toBool()) continue;
                const QString tag = rel.value(QStringLiteral("tag_name")).toString().trimmed();
                const SemVer ver = parseSemVer(tag);
                if (!ver.valid) continue;
                const bool isPre = rel.value(QStringLiteral("prerelease")).toBool() || (ver.rank < 3);
                if (isPre && !allowBeta) continue;
                if (!bestVer.valid || ver > bestVer) {
                    bestVer = ver;
                    bestRel = rel;
                }
            }

            if (!bestVer.valid) {
                info[QStringLiteral("updateAvailable")] = false;
                info[QStringLiteral("noReleaseInChannel")] = true;
                m_updateInfo = info;
                emit updateStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }

            QString assetName;
            QString assetUrl;
            qint64 assetSize = 0;
            QString shaUrl;
            const QString expectedName = expectedPlatformInstallerName(bestRel.value(QStringLiteral("tag_name")).toString());
            for (const QJsonValue& av : bestRel.value(QStringLiteral("assets")).toArray()) {
                const QJsonObject a = av.toObject();
                const QString n = a.value(QStringLiteral("name")).toString();
                if (n == expectedName) {
                    assetName = n;
                    assetUrl = a.value(QStringLiteral("browser_download_url")).toString();
                    assetSize = a.value(QStringLiteral("size")).toInteger();
                } else if (n == expectedName + QStringLiteral(".sha256")) {
                    shaUrl = a.value(QStringLiteral("browser_download_url")).toString();
                }
            }

            const bool complete = !assetUrl.isEmpty() && !shaUrl.isEmpty();
            if (bestVer > cur && !complete) {
                info[QStringLiteral("error")] = trText(QStringLiteral("新版本缺少安装包或校验文件"), QStringLiteral("Missing installer or checksum"));
            }
            info["localAhead"] = cur > bestVer;
            info[QStringLiteral("updateAvailable")] = (bestVer > cur) && complete;
            info[QStringLiteral("latestVersion")] = bestRel.value(QStringLiteral("tag_name")).toString();
            info[QStringLiteral("releaseUrl")] = bestRel.value(QStringLiteral("html_url")).toString(QString::fromLatin1(GITHUB_RELEASES_WEB));
            info[QStringLiteral("releaseNotes")] = bestRel.value(QStringLiteral("body")).toString();
            info[QStringLiteral("assetName")] = assetName;
            info[QStringLiteral("assetUrl")] = assetUrl;
            info[QStringLiteral("assetSize")] = assetSize;
            info[QStringLiteral("sha256Url")] = shaUrl;
            m_updateInfo = info;
            emit updateStateChanged();
            broadcastStateToAllInstances(this);
        });
    };
    (*doFetch)(0);
}

void GracefulMelodyController::abortActiveUpdateReplies()
{
    if (m_downloadReply) {
        QNetworkReply* r = m_downloadReply;
        m_downloadReply = nullptr;
        r->disconnect(this);
        r->abort();
        r->deleteLater();
    }
    const auto active = m_downloadActiveChunks.keys();
    m_downloadActiveChunks.clear();
    m_downloadChunkReceived.clear();
    m_downloadPendingChunks.clear();
    for (QNetworkReply* r : active) {
        if (!r) continue;
        r->disconnect(this);
        r->abort();
        r->deleteLater();
    }
}

void GracefulMelodyController::saveUpdateResumeMeta() const
{
    if (m_downloadMetaPath.isEmpty()) return;
    QJsonArray doneArr;
    QList<int> sorted = m_downloadCompletedChunks.values();
    std::sort(sorted.begin(), sorted.end());
    for (int idx : sorted) doneArr.append(idx);
    QJsonObject meta;
    meta[QStringLiteral("url")] = m_downloadCanonicalUrl;
    meta[QStringLiteral("sha256Url")] = m_downloadShaUrl;
    meta[QStringLiteral("totalSize")] = m_downloadTotalBytes;
    meta[QStringLiteral("chunkSize")] = m_downloadChunkSize;
    meta[QStringLiteral("completed")] = doneArr;
    writeAtomic(m_downloadMetaPath, QJsonDocument(meta).toJson(QJsonDocument::Compact));
}

void GracefulMelodyController::startUpdateDownload()
{
    const QString urlStr = m_updateInfo.value(QStringLiteral("assetUrl")).toString();
    const QString name = m_updateInfo.value(
        QStringLiteral("assetName"),
        expectedPlatformInstallerName(QString::fromLatin1(CURRENT_APP_VERSION))).toString();
    const QString shaUrl = m_updateInfo.value(QStringLiteral("sha256Url")).toString();
    if (!m_updateInfo.value("updateAvailable").toBool() || urlStr.isEmpty() || shaUrl.isEmpty() || m_downloadingUpdate || m_checkingUpdate) {
        return;
    }

    if (m_scoreModified || m_sidecarBusy || m_downloadingExtension) {
        m_downloadProgress = {
            {"state", "error"},
            {"error", trText(QStringLiteral("请先保存乐谱并等待其他任务完成"), QStringLiteral("Save your score and finish pending jobs first."))}
        };
        emit updateStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    abortActiveUpdateReplies();
    if (m_downloadFile) {
        m_downloadFile->close();
        delete m_downloadFile;
        m_downloadFile = nullptr;
    }

    const QString safeName = QFileInfo(name).fileName();
    const QString dlDir = userDataRoot() + QStringLiteral("/updates");
    QDir().mkpath(dlDir);
    m_downloadTargetPath = dlDir + QStringLiteral("/") + safeName;
    m_downloadPartPath = m_downloadTargetPath + QStringLiteral(".part");
    m_downloadMetaPath = m_downloadTargetPath + QStringLiteral(".part.json");
    m_downloadCanonicalUrl = urlStr;
    m_downloadEffectiveUrl = urlStr;
    m_downloadShaUrl = shaUrl;
    m_downloadCancelRequested = false;
    m_downloadParallelActive = false;
    m_downloadCompletedChunks.clear();
    m_downloadPendingChunks.clear();
    m_downloadCompletedBytes = 0;
    m_downloadSessionStartBytes = 0;
    m_downloadLastEmitMs = -1000;
    const int sessionId = ++m_downloadSessionId;

    const qint64 expectedSize = m_updateInfo.value(QStringLiteral("assetSize")).toLongLong();
    const qint64 envMin = qEnvironmentVariableIntValue("GM_QA_UPDATE_RANGE_MIN");
    const qint64 parallelThreshold = (envMin >= 4096) ? envMin : (4LL * 1024 * 1024);

    if (expectedSize < parallelThreshold) {
        startSingleStreamUpdateDownload(urlStr, shaUrl, expectedSize, sessionId);
        return;
    }

    m_downloadingUpdate = true;
    m_downloadTimer.start();
    m_downloadProgress = {
        { QStringLiteral("state"), QStringLiteral("downloading") },
        { QStringLiteral("percent"), 0.0 },
        { QStringLiteral("downloadedMb"), 0.0 },
        { QStringLiteral("totalMb"), expectedSize / (1024.0 * 1024.0) },
        { QStringLiteral("speedMbps"), 0.0 },
    };
    emit updateStateChanged();
    broadcastStateToAllInstances(this);

    QNetworkRequest probeReq{ QUrl(urlStr) };
    probeReq.setRawHeader("User-Agent", appUserAgent());
    probeReq.setRawHeader("Range", "bytes=0-0");
    probeReq.setAttribute(QNetworkRequest::RedirectPolicyAttribute, QNetworkRequest::NoLessSafeRedirectPolicy);
    probeReq.setTransferTimeout(20000);
    QNetworkReply* probeReply = m_nam->get(probeReq);
    m_downloadReply = probeReply;

    // F01: Abort probe immediately on non-206 headers so a 200-only server never streams 480 MB into RAM!
    connect(probeReply, &QNetworkReply::metaDataChanged, this, [this, probeReply, urlStr, shaUrl, expectedSize, sessionId]() {
        if (sessionId != m_downloadSessionId || m_downloadCancelRequested || m_downloadReply != probeReply) return;
        const int httpStatus = probeReply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
        if (httpStatus <= 0 || (httpStatus >= 300 && httpStatus < 400) || httpStatus == 206) return;
        m_downloadReply = nullptr;
        probeReply->disconnect(this);
        probeReply->abort();
        probeReply->deleteLater();
        if (httpStatus == 200 || httpStatus == 416) {
            startSingleStreamUpdateDownload(urlStr, shaUrl, expectedSize, sessionId);
        } else {
            m_downloadingUpdate = false;
            m_downloadProgress = {
                { QStringLiteral("state"), QStringLiteral("error") },
                { QStringLiteral("error"), QStringLiteral("HTTP %1").arg(httpStatus) },
            };
            emit updateStateChanged();
            broadcastStateToAllInstances(this);
        }
    });

    connect(probeReply, &QNetworkReply::finished, this, [this, probeReply, urlStr, shaUrl, expectedSize, parallelThreshold, sessionId]() {
        if (m_downloadReply == probeReply) m_downloadReply = nullptr;
        const auto err = probeReply->error();
        const QString errStr = probeReply->errorString();
        const int httpStatus = probeReply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
        const QString contentRange = QString::fromLatin1(probeReply->rawHeader("Content-Range")).trimmed();
        const QString resolvedUrl = probeReply->url().isValid() ? probeReply->url().toString() : urlStr;
        probeReply->readAll();
        probeReply->deleteLater();

        if (sessionId != m_downloadSessionId || m_downloadCancelRequested) return;

        if (err == QNetworkReply::NoError && httpStatus == 206) {
            static const QRegularExpression crRe(QStringLiteral("^bytes\\s+0-0/(\\d+)$"), QRegularExpression::CaseInsensitiveOption);
            const auto m = crRe.match(contentRange);
            if (m.hasMatch()) {
                const qint64 totalSize = m.captured(1).toLongLong();
                if (expectedSize > 0 && totalSize != expectedSize) {
                    m_downloadingUpdate = false;
                    m_downloadProgress = {
                        { QStringLiteral("state"), QStringLiteral("error") },
                        { QStringLiteral("error"), trText(QStringLiteral("安装包大小与版本信息不符，已停止更新"), QStringLiteral("Installer size mismatch. Update stopped.")) },
                    };
                    emit updateStateChanged();
                    broadcastStateToAllInstances(this);
                    return;
                }
                if (totalSize >= parallelThreshold) {
                    startParallelUpdateDownload(urlStr, resolvedUrl, shaUrl, totalSize, sessionId);
                    return;
                }
            }
        }

        if (err != QNetworkReply::NoError && httpStatus != 416 && httpStatus != 200) {
            m_downloadingUpdate = false;
            m_downloadProgress = {
                { QStringLiteral("state"), QStringLiteral("error") },
                { QStringLiteral("error"), errStr },
            };
            emit updateStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }

        // Server does not advertise byte ranges — fall back seamlessly to single-stream download.
        startSingleStreamUpdateDownload(urlStr, shaUrl, expectedSize, sessionId);
    });
}

void GracefulMelodyController::startParallelUpdateDownload(const QString& canonicalUrl, const QString& resolvedUrl,
                                                           const QString& shaUrl, qint64 totalSize, int sessionId)
{
    if (sessionId != m_downloadSessionId || m_downloadCancelRequested) return;

    m_downloadParallelActive = true;
    m_downloadCanonicalUrl = canonicalUrl;
    m_downloadEffectiveUrl = resolvedUrl.isEmpty() ? canonicalUrl : resolvedUrl;
    m_downloadShaUrl = shaUrl;
    m_downloadTotalBytes = totalSize;
    m_downloadChunkSize = (totalSize >= 32LL * 1024 * 1024)
        ? (8LL * 1024 * 1024)
        : std::max<qint64>(64 * 1024, (totalSize + 7) / 8);
    const int numChunks = static_cast<int>((totalSize + m_downloadChunkSize - 1) / m_downloadChunkSize);

    m_downloadCompletedChunks.clear();
    bool resumed = false;
    QFile metaFile(m_downloadMetaPath);
    if (QFileInfo::exists(m_downloadPartPath)
        && QFileInfo(m_downloadPartPath).size() == totalSize
        && metaFile.open(QIODevice::ReadOnly)) {
        const QJsonObject meta = QJsonDocument::fromJson(metaFile.readAll()).object();
        metaFile.close();
        if (meta.value(QStringLiteral("url")).toString() == canonicalUrl
            && meta.value(QStringLiteral("sha256Url")).toString() == shaUrl
            && meta.value(QStringLiteral("totalSize")).toInteger(-1) == totalSize
            && meta.value(QStringLiteral("chunkSize")).toInteger(-1) == m_downloadChunkSize) {
            for (const QJsonValue& v : meta.value(QStringLiteral("completed")).toArray()) {
                const int idx = v.toInt(-1);
                if (idx >= 0 && idx < numChunks) m_downloadCompletedChunks.insert(idx);
            }
            resumed = !m_downloadCompletedChunks.isEmpty();
        }
    }

    if (m_downloadFile) {
        m_downloadFile->close();
        delete m_downloadFile;
        m_downloadFile = nullptr;
    }
    m_downloadFile = new QFile(m_downloadPartPath, this);
    const QIODevice::OpenMode openMode = resumed ? QIODevice::ReadWrite : (QIODevice::ReadWrite | QIODevice::Truncate);
    if (!m_downloadFile->open(openMode) || (!resumed && !m_downloadFile->resize(totalSize))) {
        m_downloadFile->close();
        delete m_downloadFile;
        m_downloadFile = nullptr;
        m_downloadingUpdate = false;
        m_downloadParallelActive = false;
        m_downloadProgress = {
            { QStringLiteral("state"), QStringLiteral("error") },
            { QStringLiteral("error"), trText(QStringLiteral("无法写入下载缓存"), QStringLiteral("Cannot write update file")) },
        };
        emit updateStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!resumed) saveUpdateResumeMeta();

    m_downloadPendingChunks.clear();
    m_downloadCompletedBytes = 0;
    for (int i = 0; i < numChunks; ++i) {
        const qint64 s = static_cast<qint64>(i) * m_downloadChunkSize;
        const qint64 e = std::min(totalSize - 1, s + m_downloadChunkSize - 1);
        if (m_downloadCompletedChunks.contains(i)) {
            m_downloadCompletedBytes += (e - s + 1);
        } else {
            m_downloadPendingChunks.append(UpdateChunk { i, s, e, 0 });
        }
    }
    m_downloadSessionStartBytes = m_downloadCompletedBytes;
    m_downloadTimer.restart();

    const double totMb = totalSize / (1024.0 * 1024.0);
    const double dlMb = m_downloadCompletedBytes / (1024.0 * 1024.0);
    m_downloadProgress = {
        { QStringLiteral("state"), QStringLiteral("downloading") },
        { QStringLiteral("percent"), (totMb > 0.01) ? std::min(100.0, (dlMb / totMb) * 100.0) : 0.0 },
        { QStringLiteral("downloadedMb"), dlMb },
        { QStringLiteral("totalMb"), totMb },
        { QStringLiteral("speedMbps"), 0.0 },
    };
    emit updateStateChanged();
    broadcastStateToAllInstances(this);

    pumpUpdateChunkDownloads(sessionId);
}

void GracefulMelodyController::pumpUpdateChunkDownloads(int sessionId)
{
    if (sessionId != m_downloadSessionId || m_downloadCancelRequested || !m_downloadParallelActive) return;

    if (m_downloadPendingChunks.isEmpty() && m_downloadActiveChunks.isEmpty()) {
        if (m_downloadFile) {
            m_downloadFile->flush();
            m_downloadFile->close();
            delete m_downloadFile;
            m_downloadFile = nullptr;
        }
        m_downloadParallelActive = false;
        if (QFileInfo(m_downloadPartPath).size() != m_downloadTotalBytes) {
            QFile::remove(m_downloadPartPath);
            QFile::remove(m_downloadMetaPath);
            m_downloadingUpdate = false;
            m_downloadProgress = {
                { QStringLiteral("state"), QStringLiteral("error") },
                { QStringLiteral("error"), trText(QStringLiteral("安装包写入失败或大小不符，已停止更新"), QStringLiteral("Cannot write installer or size mismatch. Update stopped.")) },
            };
            emit updateStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        // F06: Verify SHA-256 directly on .part before atomically promoting to final target & deleting .part.json!
        m_downloadProgress[QStringLiteral("state")] = QStringLiteral("verifying");
        m_downloadProgress[QStringLiteral("percent")] = 100.0;
        m_downloadProgress[QStringLiteral("downloadedMb")] = m_downloadTotalBytes / (1024.0 * 1024.0);
        m_downloadProgress[QStringLiteral("totalMb")] = m_downloadTotalBytes / (1024.0 * 1024.0);
        m_downloadProgress[QStringLiteral("speedMbps")] = 0.0;
        emit updateStateChanged();
        broadcastStateToAllInstances(this);
        fetchExpectedSha256AndLaunchInstaller(m_downloadPartPath, m_downloadShaUrl);
        return;
    }

    constexpr int kMaxParallel = 6;
    while (m_downloadActiveChunks.size() < kMaxParallel && !m_downloadPendingChunks.isEmpty()) {
        const UpdateChunk chunk = m_downloadPendingChunks.takeFirst();
        const QString reqUrl = (chunk.attempts == 0) ? m_downloadEffectiveUrl : m_downloadCanonicalUrl;
        QNetworkRequest req{ QUrl(reqUrl) };
        req.setRawHeader("User-Agent", appUserAgent());
        req.setRawHeader("Range", QByteArray("bytes=") + QByteArray::number(chunk.start) + "-" + QByteArray::number(chunk.end));
        req.setAttribute(QNetworkRequest::RedirectPolicyAttribute, QNetworkRequest::NoLessSafeRedirectPolicy);
        req.setTransferTimeout(60000);
        QNetworkReply* reply = m_nam->get(req);
        m_downloadActiveChunks.insert(reply, chunk);
        m_downloadChunkReceived.insert(reply, 0);

        connect(reply, &QNetworkReply::downloadProgress, this, [this, reply, sessionId](qint64 recvd, qint64) {
            if (sessionId != m_downloadSessionId || m_downloadCancelRequested || !m_downloadActiveChunks.contains(reply)) return;
            m_downloadChunkReceived[reply] = recvd;
            const qint64 nowMs = m_downloadTimer.elapsed();
            if (nowMs - m_downloadLastEmitMs < 80) return;
            m_downloadLastEmitMs = nowMs;
            qint64 inFlight = 0;
            for (qint64 v : std::as_const(m_downloadChunkReceived)) inFlight += v;
            const qint64 dlBytes = std::min(m_downloadTotalBytes, m_downloadCompletedBytes + inFlight);
            const double sec = std::max(0.1, nowMs / 1000.0);
            const double deltaMb = std::max<qint64>(0, dlBytes - m_downloadSessionStartBytes) / (1024.0 * 1024.0);
            const double dlMb = dlBytes / (1024.0 * 1024.0);
            const double totMb = m_downloadTotalBytes / (1024.0 * 1024.0);
            m_downloadProgress[QStringLiteral("state")] = QStringLiteral("downloading");
            m_downloadProgress[QStringLiteral("percent")] = (totMb > 0.01) ? std::min(100.0, (dlMb / totMb) * 100.0) : 0.0;
            m_downloadProgress[QStringLiteral("downloadedMb")] = dlMb;
            m_downloadProgress[QStringLiteral("totalMb")] = totMb;
            m_downloadProgress[QStringLiteral("speedMbps")] = deltaMb / sec;
            emit updateStateChanged();
            broadcastStateToAllInstances(this);
        });

        connect(reply, &QNetworkReply::finished, this, [this, reply, sessionId]() {
            if (sessionId != m_downloadSessionId || m_downloadCancelRequested || !m_downloadParallelActive || !m_downloadActiveChunks.contains(reply)) {
                m_downloadActiveChunks.remove(reply);
                m_downloadChunkReceived.remove(reply);
                reply->deleteLater();
                return;
            }
            const UpdateChunk chunk = m_downloadActiveChunks.take(reply);
            m_downloadChunkReceived.remove(reply);
            const auto err = reply->error();
            const QString errStr = reply->errorString();
            const int httpStatus = reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
            const QByteArray data = (err == QNetworkReply::NoError) ? reply->readAll() : QByteArray();
            reply->deleteLater();

            const qint64 expectedLen = chunk.end - chunk.start + 1;
            const bool chunkOk = (err == QNetworkReply::NoError && httpStatus == 206 && data.size() == expectedLen);
            if (chunkOk) {
                const bool wrote = m_downloadFile
                    && m_downloadFile->seek(chunk.start)
                    && m_downloadFile->write(data) == expectedLen
                    && m_downloadFile->flush();
                if (!wrote) {
                    ++m_downloadSessionId;
                    abortActiveUpdateReplies();
                    if (m_downloadFile) {
                        m_downloadFile->close();
                        delete m_downloadFile;
                        m_downloadFile = nullptr;
                    }
                    m_downloadingUpdate = false;
                    m_downloadParallelActive = false;
                    m_downloadProgress = {
                        { QStringLiteral("state"), QStringLiteral("error") },
                        { QStringLiteral("error"), trText(QStringLiteral("安装包写入失败或大小不符，已停止更新"), QStringLiteral("Cannot write installer or size mismatch. Update stopped.")) },
                    };
                    emit updateStateChanged();
                    broadcastStateToAllInstances(this);
                    return;
                }
                m_downloadCompletedChunks.insert(chunk.index);
                m_downloadCompletedBytes += expectedLen;
                saveUpdateResumeMeta();

                qint64 inFlight = 0;
                for (qint64 v : std::as_const(m_downloadChunkReceived)) inFlight += v;
                const qint64 dlBytes = std::min(m_downloadTotalBytes, m_downloadCompletedBytes + inFlight);
                const double sec = std::max(0.1, m_downloadTimer.elapsed() / 1000.0);
                const double deltaMb = std::max<qint64>(0, dlBytes - m_downloadSessionStartBytes) / (1024.0 * 1024.0);
                const double dlMb = dlBytes / (1024.0 * 1024.0);
                const double totMb = m_downloadTotalBytes / (1024.0 * 1024.0);
                m_downloadLastEmitMs = m_downloadTimer.elapsed();
                m_downloadProgress[QStringLiteral("state")] = QStringLiteral("downloading");
                m_downloadProgress[QStringLiteral("percent")] = (totMb > 0.01) ? std::min(100.0, (dlMb / totMb) * 100.0) : 0.0;
                m_downloadProgress[QStringLiteral("downloadedMb")] = dlMb;
                m_downloadProgress[QStringLiteral("totalMb")] = totMb;
                m_downloadProgress[QStringLiteral("speedMbps")] = deltaMb / sec;
                emit updateStateChanged();
                broadcastStateToAllInstances(this);
                pumpUpdateChunkDownloads(sessionId);
                return;
            }

            if (chunk.attempts < 2) {
                if (httpStatus == 401 || httpStatus == 403) {
                    m_downloadEffectiveUrl = m_downloadCanonicalUrl;
                }
                UpdateChunk retryChunk = chunk;
                retryChunk.attempts += 1;
                m_downloadPendingChunks.prepend(retryChunk);
                QTimer::singleShot(400 * retryChunk.attempts, this, [this, sessionId]() {
                    pumpUpdateChunkDownloads(sessionId);
                });
                return;
            }

            // Exhausted retries — keep .part and .part.json intact so clicking download again resumes cleanly!
            ++m_downloadSessionId;
            abortActiveUpdateReplies();
            if (m_downloadFile) {
                m_downloadFile->flush();
                m_downloadFile->close();
                delete m_downloadFile;
                m_downloadFile = nullptr;
            }
            m_downloadingUpdate = false;
            m_downloadParallelActive = false;
            m_downloadProgress = {
                { QStringLiteral("state"), QStringLiteral("error") },
                { QStringLiteral("error"), errStr.isEmpty() ? trText(QStringLiteral("分片下载中断，请重新点击下载以断点续传"), QStringLiteral("Chunk download interrupted. Click Download to resume.")) : errStr },
            };
            emit updateStateChanged();
            broadcastStateToAllInstances(this);
        });
    }
}

void GracefulMelodyController::startSingleStreamUpdateDownload(const QString& urlStr, const QString& shaUrl,
                                                               qint64 expectedSize, int sessionId)
{
    if (sessionId != m_downloadSessionId || m_downloadCancelRequested) return;
    const QString dlDir = userDataRoot() + QStringLiteral("/updates/") + QUuid::createUuid().toString(QUuid::Id128);
    QDir().mkpath(dlDir);
    m_downloadTargetPath = dlDir + QStringLiteral("/") + QFileInfo(m_downloadTargetPath).fileName();

    if (m_downloadFile) {
        m_downloadFile->close();
        delete m_downloadFile;
        m_downloadFile = nullptr;
    }
    m_downloadFile = new QFile(m_downloadTargetPath, this);
    if (!m_downloadFile->open(QIODevice::WriteOnly | QIODevice::Truncate)) {
        m_downloadingUpdate = false;
        m_downloadProgress[QStringLiteral("state")] = QStringLiteral("error");
        m_downloadProgress[QStringLiteral("error")] = trText(QStringLiteral("无法写入下载缓存"), QStringLiteral("Cannot write update file"));
        emit updateStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    m_downloadingUpdate = true;
    m_downloadParallelActive = false;
    m_downloadTimer.start();
    m_downloadProgress = {
        { QStringLiteral("state"), QStringLiteral("downloading") },
        { QStringLiteral("percent"), 0.0 },
        { QStringLiteral("downloadedMb"), 0.0 },
        { QStringLiteral("totalMb"), expectedSize / (1024.0 * 1024.0) },
        { QStringLiteral("speedMbps"), 0.0 },
    };
    emit updateStateChanged();
    broadcastStateToAllInstances(this);

    QNetworkRequest req{ QUrl(urlStr) };
    req.setRawHeader("User-Agent", appUserAgent());
    req.setAttribute(QNetworkRequest::RedirectPolicyAttribute, QNetworkRequest::NoLessSafeRedirectPolicy);
    req.setTransferTimeout(120000);
    QNetworkReply* singleReply = m_nam->get(req);
    m_downloadReply = singleReply;

    connect(singleReply, &QNetworkReply::readyRead, this, [this, singleReply, sessionId]() {
        if (sessionId != m_downloadSessionId || m_downloadCancelRequested || m_downloadReply != singleReply) return;
        if (m_downloadFile) {
            const QByteArray data = singleReply->readAll();
            if (m_downloadFile->write(data) != data.size()) {
                m_downloadFile->setProperty("writeFailed", true);
                singleReply->abort();
            }
        }
    });

    connect(singleReply, &QNetworkReply::downloadProgress, this, [this, singleReply, expectedSize, sessionId](qint64 recvd, qint64 total) {
        if (sessionId != m_downloadSessionId || m_downloadCancelRequested || m_downloadReply != singleReply) return;
        const double sec = std::max(0.1, m_downloadTimer.elapsed() / 1000.0);
        const double dlMb = recvd / (1024.0 * 1024.0);
        const double totMb = (total > 0 ? total : expectedSize) / (1024.0 * 1024.0);
        const double pct = (totMb > 0.01) ? std::min(100.0, (dlMb / totMb) * 100.0) : 0.0;
        m_downloadProgress[QStringLiteral("state")] = QStringLiteral("downloading");
        m_downloadProgress[QStringLiteral("percent")] = pct;
        m_downloadProgress[QStringLiteral("downloadedMb")] = dlMb;
        m_downloadProgress[QStringLiteral("totalMb")] = totMb;
        m_downloadProgress[QStringLiteral("speedMbps")] = dlMb / sec;
        emit updateStateChanged();
        broadcastStateToAllInstances(this);
    });

    connect(singleReply, &QNetworkReply::finished, this, [this, singleReply, shaUrl, expectedSize, sessionId]() {
        if (m_downloadReply == singleReply) m_downloadReply = nullptr;
        if (sessionId != m_downloadSessionId || m_downloadCancelRequested) {
            singleReply->deleteLater();
            return;
        }
        bool storageError = !m_downloadFile;
        if (m_downloadFile) {
            storageError = m_downloadFile->property("writeFailed").toBool();
            if (singleReply->isOpen() && !storageError) {
                const QByteArray tail = singleReply->readAll();
                storageError = m_downloadFile->write(tail) != tail.size();
            }
            if (!m_downloadFile->flush()) storageError = true;
            m_downloadFile->close();
            delete m_downloadFile;
            m_downloadFile = nullptr;
        }
        const auto err = singleReply->error();
        const QString errStr = singleReply->errorString();
        singleReply->deleteLater();

        if (storageError || (err == QNetworkReply::NoError && expectedSize > 0 && QFileInfo(m_downloadTargetPath).size() != expectedSize)) {
            m_downloadingUpdate = false;
            QFile::remove(m_downloadTargetPath);
            m_downloadProgress["state"] = "error";
            m_downloadProgress["error"] = trText(QStringLiteral("安装包写入失败或大小不符，已停止更新"), QStringLiteral("Cannot write installer or size mismatch. Update stopped."));
            emit updateStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (err != QNetworkReply::NoError) {
            m_downloadingUpdate = false;
            QFile::remove(m_downloadTargetPath);
            m_downloadProgress[QStringLiteral("state")] = (err == QNetworkReply::OperationCanceledError) ? QStringLiteral("cancelled") : QStringLiteral("error");
            m_downloadProgress[QStringLiteral("error")] = errStr;
            emit updateStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }

        m_downloadProgress[QStringLiteral("state")] = QStringLiteral("verifying");
        m_downloadProgress[QStringLiteral("percent")] = 100.0;
        emit updateStateChanged();
        broadcastStateToAllInstances(this);
        fetchExpectedSha256AndLaunchInstaller(m_downloadTargetPath, shaUrl);
    });
}

void GracefulMelodyController::cancelUpdateDownload()
{
    if (!m_downloadingUpdate && !m_downloadReply && m_downloadActiveChunks.isEmpty()) {
        return;
    }
    const bool wasParallel = m_downloadParallelActive;
    m_downloadCancelRequested = true;
    ++m_downloadSessionId;
    abortActiveUpdateReplies();
    if (m_downloadFile) {
        m_downloadFile->flush();
        m_downloadFile->close();
        delete m_downloadFile;
        m_downloadFile = nullptr;
    }
    // Preserve .part + .part.json on parallel cancel so next click resumes; never leave an unverified target on disk!
    const QString prevState = m_downloadProgress.value(QStringLiteral("state")).toString();
    if (!wasParallel && !m_downloadTargetPath.isEmpty()
        && (prevState == QStringLiteral("downloading") || prevState == QStringLiteral("verifying"))) {
        QFile::remove(m_downloadTargetPath);
    }
    m_downloadingUpdate = false;
    m_downloadParallelActive = false;
    m_downloadProgress[QStringLiteral("state")] = QStringLiteral("cancelled");
    m_downloadProgress[QStringLiteral("speedMbps")] = 0.0;
    emit updateStateChanged();
    broadcastStateToAllInstances(this);
}

void GracefulMelodyController::fetchExpectedSha256AndLaunchInstaller(const QString& installerPath, const QString& sha256Url)
{
    auto computeFileSha = [](const QString& path) -> QString {
        QFile f(path);
        if (!f.open(QIODevice::ReadOnly)) return QString();
        QCryptographicHash hash(QCryptographicHash::Sha256);
        hash.addData(&f);
        return QString::fromLatin1(hash.result().toHex()).toLower();
    };

    if (sha256Url.isEmpty()) {
        m_downloadingUpdate = false;
        m_downloadProgress[QStringLiteral("state")] = QStringLiteral("error");
        m_downloadProgress[QStringLiteral("error")] = QStringLiteral("Missing SHA-256");
        emit updateStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    QNetworkRequest req{ QUrl(sha256Url) };
    req.setRawHeader("User-Agent", appUserAgent());
    req.setAttribute(QNetworkRequest::RedirectPolicyAttribute, QNetworkRequest::NoLessSafeRedirectPolicy);
    req.setTransferTimeout(15000);
    const int sessionId = m_downloadSessionId;
    QNetworkReply* reply = m_nam->get(req);
    m_downloadReply = reply;
    connect(reply, &QNetworkReply::finished, this, [this, reply, installerPath, computeFileSha, sessionId]() {
        if (m_downloadReply == reply) m_downloadReply = nullptr;
        if (sessionId != m_downloadSessionId || m_downloadCancelRequested) {
            reply->deleteLater();
            return;
        }
        if (reply->error() == QNetworkReply::OperationCanceledError) {
            reply->deleteLater();
            m_downloadingUpdate = false;
            m_downloadProgress[QStringLiteral("state")] = QStringLiteral("cancelled");
            emit updateStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QString shaText = QString::fromUtf8(reply->readAll()).trimmed();
        const auto err = reply->error();
        reply->deleteLater();

        const QString expected = (err == QNetworkReply::NoError && !shaText.isEmpty())
                                     ? shaText.split(QRegularExpression(QStringLiteral("\\s+"))).first().toLower()
                                     : QString();
        if (expected.size() != 64) {
            m_downloadingUpdate = false;
            QFile::remove(installerPath);
            if (installerPath == m_downloadPartPath) QFile::remove(m_downloadMetaPath);
            m_downloadProgress[QStringLiteral("state")] = QStringLiteral("error");
            m_downloadProgress[QStringLiteral("error")] = trText(QStringLiteral("无法获取有效的安装包 SHA-256 校验值，已取消启动"), QStringLiteral("Failed to fetch valid SHA-256 checksum"));
            emit updateStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QString actual = computeFileSha(installerPath);
        if (actual != expected) {
            m_downloadingUpdate = false;
            QFile::remove(installerPath);
            if (installerPath == m_downloadPartPath) QFile::remove(m_downloadMetaPath);
            m_downloadProgress[QStringLiteral("state")] = QStringLiteral("error");
            m_downloadProgress[QStringLiteral("error")] = trText(QStringLiteral("安装包 SHA-256 校验失败，已自动清理损坏文件"), QStringLiteral("Installer SHA-256 verification failed"));
            emit updateStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }

        QString finalPath = installerPath;
        if (installerPath == m_downloadPartPath && !m_downloadTargetPath.isEmpty()) {
            QFile::remove(m_downloadTargetPath);
            if (!QFile::rename(m_downloadPartPath, m_downloadTargetPath)) {
                m_downloadingUpdate = false;
                m_downloadProgress[QStringLiteral("state")] = QStringLiteral("error");
                m_downloadProgress[QStringLiteral("error")] = trText(QStringLiteral("无法写入下载缓存"), QStringLiteral("Cannot write update file"));
                emit updateStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            QFile::remove(m_downloadMetaPath);
            finalPath = m_downloadTargetPath;
        }

        m_downloadingUpdate = false;
        launchInstallerDetached(finalPath);
    });
}

void GracefulMelodyController::launchInstallerDetached(const QString& installerPath)
{
    const bool busy = m_scoreModified || m_sidecarBusy || m_downloadingExtension;
    // Development QA must never open Explorer, launch an installer or close a user's window.
    const bool isolated = qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR");
#ifdef Q_OS_WIN
    const bool started = !busy && !isolated && QProcess::startDetached(
        QStringLiteral("explorer.exe"), { QDir::toNativeSeparators(installerPath) });
#else
    const bool started = !busy && !isolated && QProcess::startDetached(
        QStringLiteral("open"), { installerPath });
#endif
    if (!started) {
        m_downloadProgress["state"] = "deferred";
        m_downloadProgress["path"] = QDir::toNativeSeparators(installerPath);
        m_downloadProgress["reason"] = busy ? QStringLiteral("busy") : QStringLiteral("launcher");
    } else {
        m_downloadProgress["state"] = "launching";
    }
    emit updateStateChanged();
    broadcastStateToAllInstances(this);
    if (!started) return;
    QTimer::singleShot(1200, qApp, []() {
        for (const auto* instance : activeInstances()) {
            if (instance->m_scoreModified || instance->m_sidecarBusy || instance->m_downloadingExtension) return;
        }
        for (auto* w : QGuiApplication::topLevelWindows()) if (w->isVisible() && !w->parent()) w->close();
    });
}
