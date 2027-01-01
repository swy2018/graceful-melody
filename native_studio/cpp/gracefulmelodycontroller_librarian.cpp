/*
 * SPDX-License-Identifier: GPL-3.0-only
 * 丝竹雅韵 (Graceful Melody) — Native C++20/Qt6 Orchestral Studio Controller
 */

#include "gracefulmelodycontroller_internal.h"
#include <QCryptographicHash>
#include <QMutex>
#include <QMutexLocker>

using namespace mu::appshell;
using namespace mu::appshell::gm_internal;
using namespace mu::notation;
using namespace mu::engraving;
using namespace muse;
using namespace muse::actions;

namespace {
// RAII temporary file owned by QHttpMultiPart/QNetworkReply so Windows file handles are ALWAYS
// closed before removal even if the controller is destroyed while a request is in flight (B8-08).
class TempAutoDeleteFile final : public QFile {
public:
    explicit TempAutoDeleteFile(const QString& path, QObject* parent = nullptr)
        : QFile(path, parent) {}
    ~TempAutoDeleteFile() override
    {
        const QString p = fileName();
        if (isOpen()) {
            close();
        }
        if (!p.isEmpty()) {
            QFile::remove(p);
        }
    }
};

// Read movement files once into immutable snapshots and hash the EXACT bytes uploaded (R2-02, zero TOCTOU & zero C4996).
static bool loadMovementSnapshots(
    const QStringList& filePaths,
    const QString& rosterClean,
    QList<QPair<QString, QByteArray>>& outSnapshots,
    QString& outKey,
    QStringList& outBadFiles)
{
    outSnapshots.clear();
    outKey.clear();
    outBadFiles.clear();
    if (filePaths.isEmpty()) return false;
    QCryptographicHash h(QCryptographicHash::Sha256);
    h.addData(QByteArrayView(rosterClean.toUtf8()));
    h.addData(QByteArrayView("\n", 1));
    for (const QString& fp : filePaths) {
        const QString c = fp.trimmed();
        const QFileInfo fi(c);
        if (c.isEmpty() || !fi.exists() || !fi.isFile() || !fi.isReadable() || fi.size() <= 0) {
            outBadFiles.append(c.isEmpty() ? QStringLiteral("(empty)") : fi.fileName());
            continue;
        }
        QFile f(c);
        if (!f.open(QIODevice::ReadOnly)) {
            outBadFiles.append(fi.fileName());
            continue;
        }
        const QByteArray data = f.readAll();
        f.close();
        if (data.isEmpty()) {
            outBadFiles.append(fi.fileName());
            continue;
        }
        const QByteArray canon = fi.canonicalFilePath().toUtf8();
        const QByteArray sz = QByteArray::number(data.size());
        h.addData(QByteArrayView(canon));
        h.addData(QByteArrayView("|", 1));
        h.addData(QByteArrayView(sz));
        h.addData(QByteArrayView("|", 1));
        h.addData(QByteArrayView(data));
        h.addData(QByteArrayView("\n", 1));
        outSnapshots.append({ c, data });
    }
    if (!outBadFiles.isEmpty()) {
        outSnapshots.clear();
        return false;
    }
    outKey = QString::fromLatin1(h.result().toHex());
    return !outKey.isEmpty();
}
} // namespace

// =========================================================================
// v0.9.0 Symphony Librarian Power Tools (Condense/Explode, Substitution,
// Concert Paper Layout & Saddle-Stitch Booklet PDF, Multi-Movement Batch)
// =========================================================================

void GracefulMelodyController::runCondenseWindsOnCurrent(
    const QString& partId1, const QString& partId2, const QString& combinedName, bool inPlace)
{
    if (m_sidecarBusy) return;
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
    const QString p1 = partId1.trimmed();
    const QString p2 = partId2.trimmed();
    if (p1.isEmpty() || p2.isEmpty() || p1 == p2) {
        m_sidecarError = trText(QStringLiteral("请选择两个不同的管乐/铜管声部进行并谱"), QStringLiteral("Select two distinct wind/brass parts to condense"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarError = trText(QStringLiteral("请先打开一份多声部电子总谱"), QStringLiteral("Open a multi-part score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const int revision = m_scoreRevision;
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在按交响总谱规范合并管乐共行（自动标注 a 2 / 1. / 2.）…"), QStringLiteral("Condensing wind/brass parts (a 2 / 1. / 2.)…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> sidecarGuard(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!sidecarGuard) { QFile::remove(xmlPath); return; }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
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
    addField(QStringLiteral("part_id_1"), p1);
    addField(QStringLiteral("part_id_2"), p2);
    addField(QStringLiteral("combined_name"), combinedName.trimmed());

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/condense-winds")));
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
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = trText(QStringLiteral("处理期间总谱已更改，请重试"), QStringLiteral("Score changed. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const int a2 = meta.value(QStringLiteral("a2_bars")).toInt(0);
        const int s1 = meta.value(QStringLiteral("solo1_bars")).toInt(0);
        const int s2 = meta.value(QStringLiteral("solo2_bars")).toInt(0);
        const int dv = meta.value(QStringLiteral("two_voice_bars")).toInt(0);
        const QString lbl = trText(QStringLiteral("管乐共行并谱 (a 2=%1 / 双声部=%2)"), QStringLiteral("Condense Winds (a2=%1 / 2v=%2)")).arg(a2).arg(dv);
        m_sidecarMessage = trText(QStringLiteral("并谱完成（a 2: %1 · 1.: %2 · 2.: %3 · 双声部: %4），正在载入…"), QStringLiteral("Condensed (a2:%1 1.:%2 2.:%3 2v:%4) — loading…")).arg(a2).arg(s1).arg(s2).arg(dv);
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();
        if (jid.isEmpty()) jid = QUuid::createUuid().toString(QUuid::Id128).left(8);
        downloadSidecarArtifactAndOpen(dlUrl, QStringLiteral("condensed_%1.musicxml").arg(jid), true, revision, effInPlace, lbl);
    });
}

void GracefulMelodyController::runExplodeWindsOnCurrent(
    const QString& partId, const QString& name1, const QString& name2, bool inPlace)
{
    if (m_sidecarBusy) return;
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
    const QString pid = partId.trimmed();
    if (pid.isEmpty()) {
        m_sidecarError = trText(QStringLiteral("请选择一个已并谱声部进行拆分"), QStringLiteral("Select a condensed part to explode"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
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
    m_sidecarMessage = trText(QStringLiteral("正在将共行声部拆分为两位独立乐手声部…"), QStringLiteral("Exploding condensed part into 2 independent players…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> sidecarGuard(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!sidecarGuard) { QFile::remove(xmlPath); return; }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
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
    addField(QStringLiteral("part_id"), pid);
    addField(QStringLiteral("name_1"), name1.trimmed());
    addField(QStringLiteral("name_2"), name2.trimmed());

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/explode-winds")));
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
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = trText(QStringLiteral("处理期间总谱已更改，请重试"), QStringLiteral("Score changed. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();
        if (jid.isEmpty()) jid = QUuid::createUuid().toString(QUuid::Id128).left(8);
        downloadSidecarArtifactAndOpen(dlUrl, QStringLiteral("exploded_%1.musicxml").arg(jid), true, revision, effInPlace,
                                       trText(QStringLiteral("拆分为独立双声部"), QStringLiteral("Explode Condensed Part")));
    });
}

void GracefulMelodyController::runSubstituteInstrumentOnCurrent(
    const QString& partId, const QString& targetInstrument, bool inPlace, bool preserveKeylessBrass)
{
    if (m_sidecarBusy) return;
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
    const QString pid = partId.trimmed();
    const QString tgt = targetInstrument.trimmed().toLower();
    if (pid.isEmpty() || tgt.isEmpty()) {
        m_sidecarError = trText(QStringLiteral("请选择声部和目标移调乐器"), QStringLiteral("Select part and target instrument"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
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
    m_sidecarMessage = trText(QStringLiteral("正在执行实音不变的移调乐器代吹转换…"), QStringLiteral("Substituting transposing instrument (invariant sounding pitch)…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> sidecarGuard(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!sidecarGuard) { QFile::remove(xmlPath); return; }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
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
    addField(QStringLiteral("part_id"), pid);
    addField(QStringLiteral("target_instrument"), tgt);
    addField(QStringLiteral("preserve_keyless_brass"), preserveKeylessBrass ? QStringLiteral("true") : QStringLiteral("false"));

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/substitute-instrument")));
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
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = trText(QStringLiteral("处理期间总谱已更改，请重试"), QStringLiteral("Score changed. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const QString newName = meta.value(QStringLiteral("new_name")).toString();
        const int notesCnt = meta.value(QStringLiteral("notes_updated")).toInt(0);
        const QString lbl = trText(QStringLiteral("移调代吹 → %1"), QStringLiteral("Substitute → %1")).arg(newName);
        m_sidecarMessage = trText(QStringLiteral("已转换为 %1（更新 %2 音符），正在载入…"), QStringLiteral("Converted to %1 (%2 notes) — loading…")).arg(newName).arg(notesCnt);
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();
        if (jid.isEmpty()) jid = QUuid::createUuid().toString(QUuid::Id128).left(8);
        downloadSidecarArtifactAndOpen(dlUrl, QStringLiteral("sub_%1.musicxml").arg(jid), true, revision, effInPlace, lbl);
    });
}

void GracefulMelodyController::runConcertLayoutOnCurrent(const QString& preset, bool consolidateMultirests, bool inPlace, int startPageNumber)
{
    if (m_sidecarBusy) return;
    if (startPageNumber < 1 || startPageNumber > 9999) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("起始页码必须介于 1 到 9999 之间"), QStringLiteral("startPageNumber must be between 1 and 9999"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
    const QString pr = preset.trimmed().isEmpty() ? QStringLiteral("b4") : preset.trimmed().toLower();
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
    m_sidecarMessage = trText(QStringLiteral("正在按乐团大开本规范排版（%1）…"), QStringLiteral("Applying concert paper layout (%1)…")).arg(pr.toUpper());
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> sidecarGuard(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!sidecarGuard) { QFile::remove(xmlPath); return; }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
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
    addField(QStringLiteral("preset"), pr);
    addField(QStringLiteral("consolidate_multirests"), consolidateMultirests ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("start_page_number"), QString::number(startPageNumber));

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/concert-layout")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, pr, revision, effInPlace]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = trText(QStringLiteral("处理期间总谱已更改，请重试"), QStringLiteral("Score changed. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();
        if (jid.isEmpty()) jid = QUuid::createUuid().toString(QUuid::Id128).left(8);
        const QString lbl = trText(QStringLiteral("乐团纸张排版 (%1)"), QStringLiteral("Concert Layout (%1)")).arg(pr.toUpper());
        downloadSidecarArtifactAndOpen(dlUrl, QStringLiteral("layout_%1_%2.musicxml").arg(pr, jid), true, revision, effInPlace, lbl);
    });
}

void GracefulMelodyController::runOptimizePageTurnsOnCurrent(
    const QString& preset, int targetBarsPerPage, bool insertVsWarnings, bool inPlace, int startPageNumber)
{
    if (m_sidecarBusy) return;
    if (startPageNumber < 1 || startPageNumber > 9999) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("起始页码必须介于 1 到 9999 之间"), QStringLiteral("startPageNumber must be between 1 and 9999"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
    const QString pr = preset.trimmed().isEmpty() ? QStringLiteral("b4") : preset.trimmed().toLower();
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
    m_sidecarMessage = trText(QStringLiteral("正在分析奇数页休止符窗口并智能优化翻页（%1）…"), QStringLiteral("Optimizing recto odd-page turns (%1)…")).arg(pr.toUpper());
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> sidecarGuard(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!sidecarGuard) { QFile::remove(xmlPath); return; }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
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
    addField(QStringLiteral("preset"), pr);
    if (targetBarsPerPage >= 4) {
        addField(QStringLiteral("target_bars_per_page"), QString::number(targetBarsPerPage));
    }
    addField(QStringLiteral("insert_vs_warnings"), insertVsWarnings ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("consolidate_multirests"), QStringLiteral("true"));
    addField(QStringLiteral("start_page_number"), QString::number(startPageNumber));

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/optimize-page-turns")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, pr, revision, effInPlace]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = trText(QStringLiteral("处理期间总谱已更改，请重试"), QStringLiteral("Score changed. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const int oddTot = meta.value(QStringLiteral("odd_turns_total")).toInt(0);
        const int restOk = meta.value(QStringLiteral("rest_aligned_turns")).toInt(0);
        const int vsCnt = meta.value(QStringLiteral("vs_warnings_added")).toInt(0);
        const QString lbl = trText(QStringLiteral("智能翻页优化（%1 处翻页：%2 休止对齐 / %3 处 V.S.）"), QStringLiteral("Smart Page Turns (%1 turns: %2 rest / %3 V.S.)")).arg(oddTot).arg(restOk).arg(vsCnt);
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();
        if (jid.isEmpty()) jid = QUuid::createUuid().toString(QUuid::Id128).left(8);
        downloadSidecarArtifactAndOpen(dlUrl, QStringLiteral("turns_%1_%2.musicxml").arg(pr, jid), true, revision, effInPlace, lbl);
    });
}

void GracefulMelodyController::postScoreTransformInPlace(
    const QString& apiPath,
    const QList<QPair<QString, QString>>& fields,
    const QString& busyMsgZh,
    const QString& busyMsgEn,
    const QString& outPrefix,
    std::function<QString(const QJsonObject&)> makeUndoLabel,
    bool inPlace)
{
    if (m_sidecarBusy) return;
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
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
    m_sidecarMessage = trText(busyMsgZh, busyMsgEn);
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> self(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        clearPendingReports();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        clearPendingReports();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱数据"), QStringLiteral("Cannot read temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    for (const auto& kv : fields) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(kv.first));
        p.setBody(kv.second.toUtf8());
        multiPart->append(p);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + apiPath));
    req.setTransferTimeout(120000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, outPrefix, makeUndoLabel, revision, effInPlace]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = trText(QStringLiteral("处理期间总谱已更改，请重试"), QStringLiteral("Score changed. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        clearPendingReports();
        if (obj.contains(QStringLiteral("audit_after")) && obj.value(QStringLiteral("audit_after")).isObject()) {
            m_pendingConsistencyAudit = obj.value(QStringLiteral("audit_after")).toObject().toVariantMap();
        }
        if (meta.contains(QStringLiteral("readiness_after")) && meta.value(QStringLiteral("readiness_after")).isObject()) {
            m_pendingReadinessReport = meta.value(QStringLiteral("readiness_after")).toObject().toVariantMap();
        }
        if (meta.contains(QStringLiteral("courtesy_added"))) {
            m_pendingHygieneReport = meta.toVariantMap();
        }
        if (meta.contains(QStringLiteral("keys_simplified"))) {
            m_pendingEnharmonicReport = meta.toVariantMap();
        }
        const QString lbl = makeUndoLabel ? makeUndoLabel(meta) : outPrefix;
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();
        if (jid.isEmpty()) jid = QUuid::createUuid().toString(QUuid::Id128).left(8);
        downloadSidecarArtifactAndOpen(dlUrl, QStringLiteral("%1_%2.musicxml").arg(outPrefix, jid), true, revision, effInPlace, lbl);
    });
}

void GracefulMelodyController::runSplitStringDivisiOnCurrent(const QString& partId, int startBar, int endBar, bool inPlace)
{
    const QString pid = partId.trimmed().isEmpty() ? QStringLiteral("P1") : partId.trimmed();
    QList<QPair<QString, QString>> fields{ { QStringLiteral("part_id"), pid } };
    if (startBar >= 1) fields.append({ QStringLiteral("start_bar"), QString::number(startBar) });
    if (endBar >= 1) fields.append({ QStringLiteral("end_bar"), QString::number(endBar) });
    const bool zh = isZhLang();
    postScoreTransformInPlace(
        QStringLiteral("/api/score/split-divisi"), fields,
        QStringLiteral("正在拆分弦乐 %1 外席/内席（div. 1 / div. 2）…").arg(pid),
        QStringLiteral("Splitting string divisi on %1…").arg(pid),
        QStringLiteral("divisi_split"),
        [zh](const QJsonObject& m) {
            const int d = m.value(QStringLiteral("divisi_bars")).toInt(0);
            return zh ? QStringLiteral("弦乐 Divisi 分台（%1 小节分奏）").arg(d)
                      : QStringLiteral("String Divisi Split (%1 div. bars)").arg(d);
        },
        inPlace);
}

void GracefulMelodyController::runCondenseStringDivisiOnCurrent(
    const QString& upperPartId, const QString& lowerPartId, const QString& combinedName, bool inPlace)
{
    QList<QPair<QString, QString>> fields{
        { QStringLiteral("upper_part_id"), upperPartId.trimmed() },
        { QStringLiteral("lower_part_id"), lowerPartId.trimmed() },
    };
    if (!combinedName.trimmed().isEmpty()) {
        fields.append({ QStringLiteral("combined_name"), combinedName.trimmed() });
    }
    const bool zh = isZhLang();
    postScoreTransformInPlace(
        QStringLiteral("/api/score/condense-divisi"), fields,
        QStringLiteral("正在将弦乐分台合回统一声部（div. / unis.）…"),
        QStringLiteral("Condensing string divisi desks…"),
        QStringLiteral("divisi_condense"),
        [zh](const QJsonObject& m) {
            const int d = m.value(QStringLiteral("divisi_bars")).toInt(0);
            return zh ? QStringLiteral("弦乐 Divisi 合回（%1 小节分奏）").arg(d)
                      : QStringLiteral("String Divisi Condense (%1 div. bars)").arg(d);
        },
        inPlace);
}

void GracefulMelodyController::runConvertPartClefOnCurrent(
    const QString& partId, const QString& targetClef, int startBar, int endBar, bool inPlace)
{
    const QString pid = partId.trimmed().isEmpty() ? QStringLiteral("P1") : partId.trimmed();
    const QString clef = targetClef.trimmed().isEmpty() ? QStringLiteral("auto_ledger") : targetClef.trimmed().toLower();
    QList<QPair<QString, QString>> fields{
        { QStringLiteral("part_id"), pid },
        { QStringLiteral("target_clef"), clef },
        { QStringLiteral("start_bar"), QString::number(qMax(1, startBar)) },
    };
    if (endBar >= 1) fields.append({ QStringLiteral("end_bar"), QString::number(endBar) });
    const bool zh = isZhLang();
    postScoreTransformInPlace(
        QStringLiteral("/api/score/convert-clef"), fields,
        QStringLiteral("正在为声部 %1 执行谱号优化（%2）…").arg(pid, clef),
        QStringLiteral("Optimizing clef on %1 (%2)…").arg(pid, clef),
        QStringLiteral("clef"),
        [zh, clef](const QJsonObject& m) {
            const int sw = m.value(QStringLiteral("switches_applied")).toInt(0);
            return zh ? QStringLiteral("声部谱号优化（%1 · %2 处切换）").arg(clef).arg(sw)
                      : QStringLiteral("Part Clef Optimize (%1 · %2 switches)").arg(clef).arg(sw);
        },
        inPlace);
}

void GracefulMelodyController::runRenumberRehearsalsOnCurrent(
    const QString& style, const QString& startLetter, int intervalBars, bool inPlace)
{
    const QString st = style.trimmed().isEmpty() ? QStringLiteral("letters_skip_i") : style.trimmed().toLower();
    QList<QPair<QString, QString>> fields{
        { QStringLiteral("style"), st },
        { QStringLiteral("start_letter"), startLetter.trimmed().isEmpty() ? QStringLiteral("A") : startLetter.trimmed() },
        { QStringLiteral("interval_bars"), QString::number(qMax(0, intervalBars)) },
        { QStringLiteral("sync_all_parts"), QStringLiteral("true") },
    };
    const bool zh = isZhLang();
    postScoreTransformInPlace(
        QStringLiteral("/api/score/renumber-rehearsals"), fields,
        QStringLiteral("正在统一重编全团排练号并同步至全部声部…"),
        QStringLiteral("Renumbering & syncing rehearsal marks across all parts…"),
        QStringLiteral("rehearsals"),
        [zh](const QJsonObject& m) {
            const int cnt = m.value(QStringLiteral("marks_count")).toInt(0);
            return zh ? QStringLiteral("统一排练号重编（%1 处全团同步）").arg(cnt)
                      : QStringLiteral("Renumber Rehearsal Marks (%1 synced)").arg(cnt);
        },
        inPlace);
}

void GracefulMelodyController::runAuditScoreConsistencyOnCurrent()
{
    if (m_sidecarBusy) return;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const int revision = m_scoreRevision;
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在全团体检（核对全部声部拍号、排练号、反复、延长记号与速度）…"), QStringLiteral("Auditing full-orchestra structural consistency…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> sidecarGuard(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!sidecarGuard) { QFile::remove(xmlPath); return; }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱数据"), QStringLiteral("Cannot read temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/audit-consistency")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, revision]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);
        m_sidecarBusy = false;

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("核查期间总谱已更改，请重试"), QStringLiteral("Score changed. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        m_consistencyAudit = obj.toVariantMap();
        const QString sum = isZhLang() ? obj.value(QStringLiteral("summary_zh")).toString()
                                       : obj.value(QStringLiteral("summary_en")).toString();
        m_sidecarMessage = sum;
        setStatusBanner(sum);
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
    });
}

void GracefulMelodyController::runSyncStructuralMarksOnCurrent(bool inPlace)
{
    const bool zh = isZhLang();
    postScoreTransformInPlace(
        QStringLiteral("/api/score/sync-structural"), {},
        QStringLiteral("正在将主声部排练号、拍号、反复、延长记号与速度同步至全团…"),
        QStringLiteral("Syncing structural marks across all orchestral parts…"),
        QStringLiteral("sync_struct"),
        [zh](const QJsonObject& m) {
            const int fx = m.value(QStringLiteral("fixes_applied")).toInt(0);
            return zh ? QStringLiteral("全团结构标记同步（修复 %1 处）").arg(fx)
                      : QStringLiteral("Sync Structural Marks (%1 fixes)").arg(fx);
        },
        inPlace);
}

void GracefulMelodyController::runExportStageDeskKitOnCurrent(const QString& rosterPreset, const QString& paperPreset)
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString roster = rosterPreset.trimmed().isEmpty() ? QStringLiteral("classical_12_10_8_8_6") : rosterPreset.trimmed().toLower();
    const QString paper = paperPreset.trimmed().isEmpty() ? QStringLiteral("b4") : paperPreset.trimmed().toLower();
    QString baseName = m_scoreTitle.trimmed().isEmpty() ? QStringLiteral("score") : m_scoreTitle.trimmed();
    baseName.replace(QRegularExpression(QStringLiteral("[\\\\/:*?\"<>|]")), QStringLiteral("_"));
    QString savePath;
    QPointer<GracefulMelodyController> self(this);
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        savePath = userExportsDir() + QStringLiteral("/selftest_desk_kit_%1.zip").arg(roster);
    } else {
        savePath = pickSaveFile(
            trText(QStringLiteral("导出乐团登台谱台分发印制包 (ZIP)"), QStringLiteral("Export Stage-Ready Desk Distribution Kit (ZIP)")),
            QStringLiteral("%1_%2_stage_kit.zip").arg(baseName, roster),
            QStringLiteral("ZIP Archive (*.zip)"));
    }
    if (!self || savePath.isEmpty()) return;
    // Re-check busy & score state AFTER modal file dialog (event loop ran during pickSaveFile!)
    if (m_sidecarBusy || !m_hasScore) return;
    if (!savePath.endsWith(QStringLiteral(".zip"), Qt::CaseInsensitive)) {
        savePath += QStringLiteral(".zip");
    }
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarError = trText(QStringLiteral("无法导出临时乐谱数据"), QStringLiteral("Failed to export temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在生成全团登台谱台印制包（封面目录 + 逐台盖章分谱 PDF）…"), QStringLiteral("Building Stage-Ready Desk Distribution Print Kit (ZIP)…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> sidecarGuard(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!sidecarGuard) { QFile::remove(xmlPath); return; }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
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
    addField(QStringLiteral("roster_preset"), roster);
    addField(QStringLiteral("paper_preset"), paper);
    // Use fast deterministic stamping in selftest mode to keep automated QA brisk while still testing full ZIP/PDF pipeline
    addField(QStringLiteral("engrave_with_musescore"), qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR") ? QStringLiteral("false") : QStringLiteral("true"));

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/stage-desk-kit")));
    req.setTransferTimeout(180000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, savePath]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        const int partsCnt = meta.value(QStringLiteral("parts_count")).toInt(0);
        const int desksCnt = meta.value(QStringLiteral("total_desk_copies")).toInt(0);
        const int pagesCnt = meta.value(QStringLiteral("total_printed_pages")).toInt(0);
        const QJsonArray fbArr = meta.value(QStringLiteral("fallback_parts")).toArray();
        QStringList fbNames;
        for (const QJsonValue& fv : fbArr) {
            const QString s = fv.toString().trimmed();
            if (!s.isEmpty()) fbNames.append(s);
        }
        if (!dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("未返回有效的印制包下载链接"), QStringLiteral("Missing stage kit ZIP URL"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QNetworkRequest dlReq(QUrl(sidecarBaseUrl() + dlUrl));
        dlReq.setTransferTimeout(60000);
        QNetworkReply* dl = m_nam->get(dlReq);
        connect(dl, &QNetworkReply::finished, this, [this, dl, savePath, partsCnt, desksCnt, pagesCnt, fbNames]() {
            const int httpStatus = dl->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
            const QByteArray zipBytes = dl->readAll();
            const auto dlErr = dl->error();
            const QString dlErrStr = dl->errorString();
            dl->deleteLater();
            m_sidecarBusy = false;
            if (dlErr != QNetworkReply::NoError || (httpStatus > 0 && httpStatus != 200) || zipBytes.size() < 64 || !zipBytes.startsWith(QByteArray("\x50\x4b\x03\x04", 4))) {
                m_sidecarMessage.clear();
                m_sidecarError = dlErrStr.isEmpty() ? QStringLiteral("Stage desk kit ZIP download failed") : dlErrStr;
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            QSaveFile out(savePath);
            if (!out.open(QIODevice::WriteOnly) || out.write(zipBytes) != zipBytes.size() || !out.commit()) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("无法写入印制包 ZIP 文件"), QStringLiteral("Failed to write stage kit ZIP"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            const QString fbWarn = fbNames.isEmpty()
                ? QString()
                : (trText(QStringLiteral("（警告：%1 个声部制谱回退为占位页：%2）"), QStringLiteral(" (Warning: %1 part(s) fell back to stub PDF: %2)")).arg(fbNames.size()).arg(fbNames.join(QStringLiteral(", "))));
            const QString msg = trText(QStringLiteral("已生成乐团谱台印制包（%1 声部 / %2 份谱台 / %3 页）：%4%5"), QStringLiteral("Exported Stage Desk Kit (%1 parts / %2 desks / %3 pages): %4%5")).arg(partsCnt).arg(desksCnt).arg(pagesCnt).arg(QFileInfo(savePath).fileName()).arg(fbWarn);
            m_sidecarMessage = msg;
            if (!fbNames.isEmpty()) {
                m_sidecarError = fbWarn.trimmed();
            }
            setStatusBanner(msg);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        });
    });
}

void GracefulMelodyController::runStandardizeOrderOnCurrent(const QString& preset, bool addBrackets, bool inPlace)
{
    const QString pr = preset.trimmed().isEmpty() ? QStringLiteral("philharmonic_full") : preset.trimmed().toLower();
    QList<QPair<QString, QString>> fields{
        { QStringLiteral("preset"), pr },
        { QStringLiteral("add_section_brackets"), addBrackets ? QStringLiteral("true") : QStringLiteral("false") },
    };
    const bool zh = isZhLang();
    postScoreTransformInPlace(
        QStringLiteral("/api/score/standardize-order"), fields,
        QStringLiteral("正在按交响总谱国际标准重排声部顺序与声部组大括号…"),
        QStringLiteral("Standardizing orchestral score order & section brackets…"),
        QStringLiteral("std_order"),
        [zh](const QJsonObject& m) {
            const int cnt = m.value(QStringLiteral("parts_count")).toInt(0);
            return zh ? QStringLiteral("交响总谱顺序标准化（%1 声部）").arg(cnt)
                      : QStringLiteral("Standardize Score Order (%1 parts)").arg(cnt);
        },
        inPlace);
}

void GracefulMelodyController::runPianoReductionOnCurrent(bool appendToScore, bool includeCues, bool inPlace)
{
    QList<QPair<QString, QString>> fields{
        { QStringLiteral("append_to_score"), appendToScore ? QStringLiteral("true") : QStringLiteral("false") },
        { QStringLiteral("include_cues"), includeCues ? QStringLiteral("true") : QStringLiteral("false") },
    };
    const bool zh = isZhLang();
    // Standalone piano reduction opens as a separate score when appendToScore==false & inPlace==false
    postScoreTransformInPlace(
        QStringLiteral("/api/score/piano-reduction"), fields,
        appendToScore ? QStringLiteral("正在生成指挥/艺术指导双行钢琴缩谱并附加至总谱底部…")
                      : QStringLiteral("正在从全部声部合成实音双行指挥钢琴缩谱…"),
        appendToScore ? QStringLiteral("Appending 2-staff Conductor Piano Reduction to score…")
                      : QStringLiteral("Synthesizing standalone 2-staff Conductor Piano Reduction…"),
        QStringLiteral("piano_red"),
        [zh, appendToScore](const QJsonObject& m) {
            const int bars = m.value(QStringLiteral("measures_reduced")).toInt(0);
            if (appendToScore) {
                return zh ? QStringLiteral("附加指挥钢琴缩谱（%1 小节）").arg(bars)
                          : QStringLiteral("Append Piano Reduction (%1 bars)").arg(bars);
            }
            return zh ? QStringLiteral("指挥双行钢琴缩谱（%1 小节）").arg(bars)
                      : QStringLiteral("Conductor Piano Reduction (%1 bars)").arg(bars);
        },
        inPlace);
}

void GracefulMelodyController::runAnalyzeInstrumentationOnCurrent(const QString& rosterPreset)
{
    if (m_sidecarBusy) return;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString roster = rosterPreset.trimmed().isEmpty() ? QStringLiteral("classical_12_10_8_8_6") : rosterPreset.trimmed().toLower();
    const int revision = m_scoreRevision;
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在生成乐团编制简记、各声部音域核查与演出时长估算…"), QStringLiteral("Analyzing orchestral instrumentation, ranges & duration…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> sidecarGuard(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!sidecarGuard) { QFile::remove(xmlPath); return; }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱数据"), QStringLiteral("Cannot read temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    QHttpPart rp;
    rp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"roster_preset\""));
    rp.setBody(roster.toUtf8());
    multiPart->append(rp);

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/instrumentation")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, revision]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);
        m_sidecarBusy = false;

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("核查期间总谱已更改，请重试"), QStringLiteral("Score changed. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        m_instrumentationReport = obj.toVariantMap();
        const QString sum = isZhLang() ? obj.value(QStringLiteral("summary_zh")).toString()
                                       : obj.value(QStringLiteral("summary_en")).toString();
        m_sidecarMessage = sum;
        setStatusBanner(sum);
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
    });
}

void GracefulMelodyController::runExportInstrumentationPdfOnCurrent(const QString& rosterPreset)
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString roster = rosterPreset.trimmed().isEmpty() ? QStringLiteral("classical_12_10_8_8_6") : rosterPreset.trimmed().toLower();
    QString baseName = m_scoreTitle.trimmed().isEmpty() ? QStringLiteral("score") : m_scoreTitle.trimmed();
    baseName.replace(QRegularExpression(QStringLiteral("[\\\\/:*?\"<>|]")), QStringLiteral("_"));
    QString savePath;
    QPointer<GracefulMelodyController> self(this);
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        savePath = userExportsDir() + QStringLiteral("/selftest_instrumentation_%1.pdf").arg(roster);
    } else {
        savePath = pickSaveFile(
            trText(QStringLiteral("导出乐团编制与音域核查单 (PDF)"), QStringLiteral("Export Orchestral Instrumentation & Range Sheet (PDF)")),
            QStringLiteral("%1_instrumentation_sheet.pdf").arg(baseName),
            QStringLiteral("PDF Document (*.pdf)"));
    }
    if (!self || savePath.isEmpty()) return;
    if (m_sidecarBusy || !m_hasScore) return;
    if (!savePath.endsWith(QStringLiteral(".pdf"), Qt::CaseInsensitive)) {
        savePath += QStringLiteral(".pdf");
    }
    const int revision = m_scoreRevision;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法导出临时乐谱数据"), QStringLiteral("Failed to export temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在排版导出乐团编制与音域核查单 PDF…"), QStringLiteral("Rendering Orchestral Instrumentation & Range Sheet PDF…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> sidecarGuard(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!sidecarGuard) { QFile::remove(xmlPath); return; }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱数据"), QStringLiteral("Cannot read temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    QHttpPart rp;
    rp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"roster_preset\""));
    rp.setBody(roster.toUtf8());
    multiPart->append(rp);

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/instrumentation-pdf")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, savePath, revision]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("导出期间总谱已更改，请重试"), QStringLiteral("Score changed during export. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (!dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("未返回有效的编制单 PDF 链接"), QStringLiteral("Missing instrumentation PDF URL"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QNetworkRequest dlReq(QUrl(sidecarBaseUrl() + dlUrl));
        dlReq.setTransferTimeout(60000);
        QNetworkReply* dl = m_nam->get(dlReq);
        connect(dl, &QNetworkReply::finished, this, [this, dl, savePath, revision, meta]() {
            const int httpStatus = dl->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
            const QByteArray pdfBytes = dl->readAll();
            const auto dlErr = dl->error();
            const QString dlErrStr = dl->errorString();
            dl->deleteLater();
            m_sidecarBusy = false;
            if (revision != m_scoreRevision) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("导出期间总谱已更改，请重试"), QStringLiteral("Score changed during export. Retry."));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (dlErr != QNetworkReply::NoError || httpStatus != 200 || !completeScorePdf(pdfBytes)) {
                m_sidecarMessage.clear();
                m_sidecarError = (dlErr != QNetworkReply::NoError && !dlErrStr.isEmpty())
                    ? dlErrStr
                    : QStringLiteral("Instrumentation sheet PDF download failed");
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            QSaveFile out(savePath);
            if (!out.open(QIODevice::WriteOnly) || out.write(pdfBytes) != pdfBytes.size() || !out.commit()) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("无法写入编制单 PDF 文件"), QStringLiteral("Failed to write instrumentation PDF"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (!meta.isEmpty()) {
                m_instrumentationReport = meta.toVariantMap();
            }
            const QString msg = trText(QStringLiteral("已导出乐团编制与音域核查单：%1"), QStringLiteral("Exported Instrumentation & Range Sheet: %1")).arg(QFileInfo(savePath).fileName());
            m_sidecarMessage = msg;
            setStatusBanner(msg);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        });
    });
}

void GracefulMelodyController::runPreconcertReadinessOnCurrent(
    const QString& rosterPreset, const QString& orderPreset, const QString& paperPreset)
{
    if (m_sidecarBusy) return;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString roster = rosterPreset.trimmed().isEmpty() ? QStringLiteral("classical_12_10_8_8_6") : rosterPreset.trimmed().toLower();
    const QString order = orderPreset.trimmed().isEmpty() ? QStringLiteral("philharmonic_full") : orderPreset.trimmed().toLower();
    const QString paper = paperPreset.trimmed().isEmpty() ? QStringLiteral("b4") : paperPreset.trimmed().toLower();
    const int revision = m_scoreRevision;
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在执行登台前 5 维乐团就绪体检（声部序/一致性/音域/提示音/翻页）…"), QStringLiteral("Running 5-pillar Pre-Concert Stage-Readiness Audit…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> sidecarGuard(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!sidecarGuard) { QFile::remove(xmlPath); return; }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱数据"), QStringLiteral("Cannot read temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    for (const auto& kv : QList<QPair<QString, QString>>{
             { QStringLiteral("roster_preset"), roster },
             { QStringLiteral("order_preset"), order },
             { QStringLiteral("paper_preset"), paper },
         }) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(kv.first));
        p.setBody(kv.second.toUtf8());
        multiPart->append(p);
    }
    // B18: Forward unresolved native OMR scan checks so MuseScore's live MusicXML re-export never drops OMR uncertain flags!
    if (!m_scanChecks.isEmpty()) {
        QHttpPart up;
        up.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"omr_uncertain_json\""));
        up.setBody(QJsonDocument(QJsonArray::fromVariantList(m_scanChecks)).toJson(QJsonDocument::Compact));
        multiPart->append(up);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/preconcert-readiness")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, revision]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);
        m_sidecarBusy = false;

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("体检期间总谱已更改，请重试"), QStringLiteral("Score changed. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        m_readinessReport = obj.toVariantMap();
        const QString sum = isZhLang() ? obj.value(QStringLiteral("summary_zh")).toString()
                                       : obj.value(QStringLiteral("summary_en")).toString();
        m_sidecarMessage = sum;
        setStatusBanner(sum);
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
    });
}

void GracefulMelodyController::runExportReadinessPdfOnCurrent(
    const QString& rosterPreset, const QString& orderPreset, const QString& paperPreset)
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString roster = rosterPreset.trimmed().isEmpty() ? QStringLiteral("classical_12_10_8_8_6") : rosterPreset.trimmed().toLower();
    const QString order = orderPreset.trimmed().isEmpty() ? QStringLiteral("philharmonic_full") : orderPreset.trimmed().toLower();
    const QString paper = paperPreset.trimmed().isEmpty() ? QStringLiteral("b4") : paperPreset.trimmed().toLower();
    QString baseName = m_scoreTitle.trimmed().isEmpty() ? QStringLiteral("score") : m_scoreTitle.trimmed();
    baseName.replace(QRegularExpression(QStringLiteral("[\\\\/:*?\"<>|]")), QStringLiteral("_"));
    QString savePath;
    QPointer<GracefulMelodyController> self(this);
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        savePath = userExportsDir() + QStringLiteral("/selftest_readiness_%1.pdf").arg(paper);
    } else {
        savePath = pickSaveFile(
            trText(QStringLiteral("导出登台前乐团就绪证书 (PDF)"), QStringLiteral("Export Pre-Concert Stage-Readiness Certificate (PDF)")),
            QStringLiteral("%1_stage_readiness_certificate.pdf").arg(baseName),
            QStringLiteral("PDF Document (*.pdf)"));
    }
    if (!self || savePath.isEmpty()) return;
    if (m_sidecarBusy || !m_hasScore) return;
    if (!savePath.endsWith(QStringLiteral(".pdf"), Qt::CaseInsensitive)) {
        savePath += QStringLiteral(".pdf");
    }
    const int revision = m_scoreRevision;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法导出临时乐谱数据"), QStringLiteral("Failed to export temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在签发登台前全团就绪认证证书 PDF…"), QStringLiteral("Generating Pre-Concert Stage-Readiness Certificate PDF…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> sidecarGuard(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!sidecarGuard) { QFile::remove(xmlPath); return; }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱数据"), QStringLiteral("Cannot read temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    for (const auto& kv : QList<QPair<QString, QString>>{
             { QStringLiteral("roster_preset"), roster },
             { QStringLiteral("order_preset"), order },
             { QStringLiteral("paper_preset"), paper },
         }) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(kv.first));
        p.setBody(kv.second.toUtf8());
        multiPart->append(p);
    }
    // B18: Forward unresolved native OMR scan checks so MuseScore's live MusicXML re-export never drops OMR uncertain flags!
    if (!m_scanChecks.isEmpty()) {
        QHttpPart up;
        up.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"omr_uncertain_json\""));
        up.setBody(QJsonDocument(QJsonArray::fromVariantList(m_scanChecks)).toJson(QJsonDocument::Compact));
        multiPart->append(up);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/preconcert-readiness-pdf")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, savePath, revision]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("导出期间总谱已更改，请重试"), QStringLiteral("Score changed during export. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (!dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("未返回有效的就绪证书 PDF 链接"), QStringLiteral("Missing readiness PDF URL"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QNetworkRequest dlReq(QUrl(sidecarBaseUrl() + dlUrl));
        dlReq.setTransferTimeout(60000);
        QNetworkReply* dl = m_nam->get(dlReq);
        connect(dl, &QNetworkReply::finished, this, [this, dl, savePath, revision, meta]() {
            const int httpStatus = dl->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
            const QByteArray pdfBytes = dl->readAll();
            const auto dlErr = dl->error();
            const QString dlErrStr = dl->errorString();
            dl->deleteLater();
            m_sidecarBusy = false;
            if (revision != m_scoreRevision) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("导出期间总谱已更改，请重试"), QStringLiteral("Score changed during export. Retry."));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (dlErr != QNetworkReply::NoError || httpStatus != 200 || !completeScorePdf(pdfBytes)) {
                m_sidecarMessage.clear();
                m_sidecarError = (dlErr != QNetworkReply::NoError && !dlErrStr.isEmpty())
                    ? dlErrStr
                    : QStringLiteral("Readiness certificate PDF download failed");
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            QSaveFile out(savePath);
            if (!out.open(QIODevice::WriteOnly) || out.write(pdfBytes) != pdfBytes.size() || !out.commit()) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("无法写入登台就绪证书 PDF 文件"), QStringLiteral("Failed to write readiness PDF"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (!meta.isEmpty()) {
                m_readinessReport = meta.toVariantMap();
            }
            const QString msg = trText(QStringLiteral("已导出登台前乐团就绪证书：%1"), QStringLiteral("Exported Pre-Concert Readiness Certificate: %1")).arg(QFileInfo(savePath).fileName());
            m_sidecarMessage = msg;
            setStatusBanner(msg);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        });
    });
}

void GracefulMelodyController::runAutoPrepareStageOnCurrent(
    const QString& orderPreset, const QString& paperPreset, const QString& rosterPreset, bool inPlace)
{
    const QString ord = orderPreset.trimmed().isEmpty() ? QStringLiteral("philharmonic_full") : orderPreset.trimmed().toLower();
    const QString pap = paperPreset.trimmed().isEmpty() ? QStringLiteral("b4") : paperPreset.trimmed().toLower();
    const QString ros = rosterPreset.trimmed().isEmpty() ? QStringLiteral("classical_12_10_8_8_6") : rosterPreset.trimmed().toLower();
    QList<QPair<QString, QString>> fields{
        { QStringLiteral("order_preset"), ord },
        { QStringLiteral("paper_preset"), pap },
        { QStringLiteral("roster_preset"), ros },
        { QStringLiteral("add_cues"), QStringLiteral("true") },
        { QStringLiteral("min_rest_bars"), QStringLiteral("12") },
    };
    if (!m_scanChecks.isEmpty()) {
        fields.append({
            QStringLiteral("omr_uncertain_json"),
            QString::fromUtf8(QJsonDocument(QJsonArray::fromVariantList(m_scanChecks)).toJson(QJsonDocument::Compact)),
        });
    }
    const bool zh = isZhLang();
    postScoreTransformInPlace(
        QStringLiteral("/api/score/auto-prepare"), fields,
        QStringLiteral("正在一键执行交响登台全套准备（排序→同步→提示音→智能翻页）…"),
        QStringLiteral("Running one-click orchestral stage preparation…"),
        QStringLiteral("stage_ready"),
        [zh](const QJsonObject& m) {
            const int b = m.value(QStringLiteral("before_score")).toInt(0);
            const int a = m.value(QStringLiteral("after_score")).toInt(0);
            return zh ? QStringLiteral("一键登台准备（%1→%2/100）").arg(b).arg(a)
                      : QStringLiteral("Stage Auto-Prepare (%1->%2/100)").arg(b).arg(a);
        },
        inPlace);
}

void GracefulMelodyController::runConvertPitchModeOnCurrent(const QString& targetMode, bool inPlace, bool keylessBrass)
{
    const QString mode = targetMode.trimmed().toLower() == QStringLiteral("transposed")
        ? QStringLiteral("transposed")
        : QStringLiteral("concert");
    QList<QPair<QString, QString>> fields{
        { QStringLiteral("target_mode"), mode },
        { QStringLiteral("preserve_octave_transposers"), QStringLiteral("true") },
        { QStringLiteral("keyless_brass"), keylessBrass ? QStringLiteral("true") : QStringLiteral("false") },
        { QStringLiteral("include_preview"), QStringLiteral("false") },
    };
    const bool zh = isZhLang();
    const bool toConcert = (mode == QStringLiteral("concert"));
    postScoreTransformInPlace(
        QStringLiteral("/api/score/pitch-mode"), fields,
        toConcert ? QStringLiteral("正在将整部总谱无损切换为实音总谱（C 调总谱）…")
                  : QStringLiteral("正在将整部总谱无损切换为移调乐器记谱总谱…"),
        toConcert ? QStringLiteral("Converting full score to Concert Pitch (C Score)…")
                  : QStringLiteral("Converting full score to Transposed Written Score…"),
        mode,
        [zh, toConcert](const QJsonObject&) {
            if (toConcert) {
                return zh ? QStringLiteral("切换为实音总谱 (C 调总谱)") : QStringLiteral("Convert to Concert Pitch Score");
            }
            return zh ? QStringLiteral("切换为移调记谱总谱") : QStringLiteral("Convert to Transposed Score");
        },
        inPlace);
}

void GracefulMelodyController::runNotationHygieneOnCurrent(const QString& cautionaryStyle, bool inPlace)
{
    const QString style = cautionaryStyle.trimmed().toLower() == QStringLiteral("plain")
        ? QStringLiteral("plain")
        : QStringLiteral("parentheses");
    QList<QPair<QString, QString>> fields{
        { QStringLiteral("cautionary_style"), style },
        { QStringLiteral("add_courtesy_next_bar"), QStringLiteral("true") },
        { QStringLiteral("add_courtesy_cross_octave"), QStringLiteral("true") },
        { QStringLiteral("close_unclosed_wedges"), QStringLiteral("true") },
        { QStringLiteral("dedup_consecutive_dynamics"), QStringLiteral("true") },
    };
    const bool zh = isZhLang();
    postScoreTransformInPlace(
        QStringLiteral("/api/score/notation-hygiene"), fields,
        QStringLiteral("正在补全乐团礼貌临时记号并闭合渐强弱线/清理重复力度…"),
        QStringLiteral("Applying orchestral courtesy accidentals, wedge closure & dynamic hygiene…"),
        QStringLiteral("hygiene"),
        [zh](const QJsonObject& m) {
            const int c = m.value(QStringLiteral("courtesy_added")).toInt(0);
            const int w = m.value(QStringLiteral("wedges_closed")).toInt(0);
            const int d = m.value(QStringLiteral("duplicate_dynamics_removed")).toInt(0);
            return zh ? QStringLiteral("乐谱规范清理（礼貌记号+%1 / 渐强线%2 / 重力度%3）").arg(c).arg(w).arg(d)
                      : QStringLiteral("Notation Hygiene (+%1 courtesy, %2 wedges, %3 dup dyn)").arg(c).arg(w).arg(d);
        },
        inPlace);
}

void GracefulMelodyController::runExportBowingTemplateOnCurrent(
    const QString& editionName, const QString& conductor, const QString& concertmaster)
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QString baseName = m_scoreTitle.trimmed().isEmpty() ? QStringLiteral("score") : m_scoreTitle.trimmed();
    baseName.replace(QRegularExpression(QStringLiteral("[\\\\/:*?\"<>|]")), QStringLiteral("_"));
    QString savePath;
    QPointer<GracefulMelodyController> self(this);
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        savePath = userExportsDir() + QStringLiteral("/selftest_bowing_pkg.gmbow.json");
    } else {
        savePath = pickSaveFile(
            trText(QStringLiteral("导出首席弓法模板包 (.gmbow.json)"), QStringLiteral("Export Concertmaster Bowing Package (.gmbow.json)")),
            QStringLiteral("%1.gmbow.json").arg(baseName),
            QStringLiteral("Graceful Melody Bowing Package (*.gmbow.json *.json)"));
    }
    if (!self || savePath.isEmpty()) return;
    if (m_sidecarBusy || !m_hasScore) return;
    if (!savePath.endsWith(QStringLiteral(".json"), Qt::CaseInsensitive)) {
        savePath += QStringLiteral(".gmbow.json");
    }
    const int revision = m_scoreRevision;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法导出临时乐谱数据"), QStringLiteral("Failed to export temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在提取首席弓法、奏法、指法与连线模板包…"), QStringLiteral("Exporting Concertmaster Bowing Package (.gmbow.json)…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> sidecarGuard(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!sidecarGuard) { QFile::remove(xmlPath); return; }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱数据"), QStringLiteral("Cannot read temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    for (const auto& kv : QList<QPair<QString, QString>>{
             { QStringLiteral("edition_name"), editionName.trimmed() },
             { QStringLiteral("conductor"), conductor.trimmed() },
             { QStringLiteral("concertmaster"), concertmaster.trimmed() },
             { QStringLiteral("strings_only"), QStringLiteral("true") },
         }) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(kv.first));
        p.setBody(kv.second.toUtf8());
        multiPart->append(p);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/bowing-template/export")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, savePath, revision]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("导出期间总谱已更改，请重试"), QStringLiteral("Score changed during export. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (!dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("未返回有效的弓法模板包链接"), QStringLiteral("Missing bowing package URL"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QNetworkRequest dlReq(QUrl(sidecarBaseUrl() + dlUrl));
        dlReq.setTransferTimeout(60000);
        QNetworkReply* dl = m_nam->get(dlReq);
        connect(dl, &QNetworkReply::finished, this, [this, dl, savePath, revision, meta]() {
            const int httpStatus = dl->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
            const QByteArray jsonBytes = dl->readAll();
            const auto dlErr = dl->error();
            const QString dlErrStr = dl->errorString();
            dl->deleteLater();
            m_sidecarBusy = false;
            if (revision != m_scoreRevision) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("导出期间总谱已更改，请重试"), QStringLiteral("Score changed during export. Retry."));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (dlErr != QNetworkReply::NoError || httpStatus != 200 || !QJsonDocument::fromJson(jsonBytes).isObject()) {
                m_sidecarMessage.clear();
                m_sidecarError = (dlErr != QNetworkReply::NoError && !dlErrStr.isEmpty())
                    ? dlErrStr
                    : QStringLiteral("Bowing package download failed");
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            QSaveFile out(savePath);
            if (!out.open(QIODevice::WriteOnly) || out.write(jsonBytes) != jsonBytes.size() || !out.commit()) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("无法写入弓法模板包文件"), QStringLiteral("Failed to write bowing package file"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (!meta.isEmpty()) {
                m_bowingTemplateReport = meta.toVariantMap();
            }
            const QString sum = isZhLang()
                ? meta.value(QStringLiteral("summary_zh")).toString(QStringLiteral("已导出首席弓法包：%1").arg(QFileInfo(savePath).fileName()))
                : meta.value(QStringLiteral("summary_en")).toString(QStringLiteral("Exported bowing package: %1").arg(QFileInfo(savePath).fileName()));
            m_sidecarMessage = sum;
            setStatusBanner(sum);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        });
    });
}

void GracefulMelodyController::runImportBowingTemplateOnCurrent(
    const QString& templateFilePath, bool overwriteExisting, bool tagRehearsalLayer, bool inPlace)
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString tplPath = templateFilePath.trimmed();
    if (tplPath.isEmpty() || !QFileInfo::exists(tplPath)) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请选择有效的 .gmbow.json 首席弓法包文件"), QStringLiteral("Select a valid .gmbow.json bowing package file"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const int revision = m_scoreRevision;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法导出临时乐谱数据"), QStringLiteral("Failed to export temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在按交响声部角色导入并应用首席弓法包…"), QStringLiteral("Importing and applying Concertmaster Bowing Package…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> self(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        clearPendingReports();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* fScore = new QFile(xmlPath, multiPart);
    auto* fTpl = new QFile(tplPath, multiPart);
    if (!fScore->open(QIODevice::ReadOnly) || !fTpl->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        clearPendingReports();
        m_sidecarError = trText(QStringLiteral("无法读取乐谱或弓法模板包文件"), QStringLiteral("Cannot read score or bowing package file"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart p1;
    p1.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    p1.setBodyDevice(fScore);
    multiPart->append(p1);
    QHttpPart p2;
    p2.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"template_file\"; filename=\"package.gmbow.json\""));
    p2.setBodyDevice(fTpl);
    multiPart->append(p2);
    for (const auto& kv : QList<QPair<QString, QString>>{
             { QStringLiteral("overwrite_existing"), overwriteExisting ? QStringLiteral("true") : QStringLiteral("false") },
             { QStringLiteral("tag_as_rehearsal_layer"), tagRehearsalLayer ? QStringLiteral("true") : QStringLiteral("false") },
         }) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(kv.first));
        p.setBody(kv.second.toUtf8());
        multiPart->append(p);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/bowing-template/import")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, fScore = QPointer<QFile>(fScore), fTpl = QPointer<QFile>(fTpl), xmlPath, revision, effInPlace]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (fScore) fScore->close();
        if (fTpl) fTpl->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = trText(QStringLiteral("导入期间总谱已更改，请重试"), QStringLiteral("Score changed during import. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        clearPendingReports();
        m_pendingBowingTemplateReport = meta.toVariantMap();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();
        if (jid.isEmpty()) jid = QUuid::createUuid().toString(QUuid::Id128).left(8);
        const int applied = meta.value(QStringLiteral("total_applied")).toInt(0);
        const QString lbl = trText(QStringLiteral("导入首席弓法包（写入 %1 处）"), QStringLiteral("Import Bowing Package (%1 marks)")).arg(applied);
        downloadSidecarArtifactAndOpen(dlUrl, QStringLiteral("bowed_%1.musicxml").arg(jid), true, revision, effInPlace, lbl);
    });
}

void GracefulMelodyController::runAnalyzePercussionOnCurrent(int minChangeoverBars)
{
    if (m_sidecarBusy) return;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const int chg = qBound(0, minChangeoverBars, 32);
    const int revision = m_scoreRevision;
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在计算打击乐最优排兵方案与定音鼓改调表…"), QStringLiteral("Computing optimal Percussion player assignment & Timpani tuning plan…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> sidecarGuard(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!sidecarGuard) { QFile::remove(xmlPath); return; }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱数据"), QStringLiteral("Cannot read temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    QHttpPart cp;
    cp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"min_changeover_bars\""));
    cp.setBody(QByteArray::number(chg));
    multiPart->append(cp);

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/percussion-plan")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, revision]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);
        m_sidecarBusy = false;

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("分析期间总谱已更改，请重试"), QStringLiteral("Score changed. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        m_percussionReport = obj.toVariantMap();
        const QString sum = isZhLang() ? obj.value(QStringLiteral("summary_zh")).toString()
                                       : obj.value(QStringLiteral("summary_en")).toString();
        m_sidecarMessage = sum;
        setStatusBanner(sum);
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
    });
}

void GracefulMelodyController::runExportPercussionPdfOnCurrent(int minChangeoverBars)
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const int chg = qBound(0, minChangeoverBars, 32);
    QString baseName = m_scoreTitle.trimmed().isEmpty() ? QStringLiteral("score") : m_scoreTitle.trimmed();
    baseName.replace(QRegularExpression(QStringLiteral("[\\\\/:*?\"<>|]")), QStringLiteral("_"));
    QString savePath;
    QPointer<GracefulMelodyController> self(this);
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        savePath = userExportsDir() + QStringLiteral("/selftest_percussion_plan.pdf");
    } else {
        savePath = pickSaveFile(
            trText(QStringLiteral("导出打击乐排兵与定音鼓调音单 (PDF)"), QStringLiteral("Export Percussion & Timpani Assignment Sheet (PDF)")),
            QStringLiteral("%1_percussion_assignment.pdf").arg(baseName),
            QStringLiteral("PDF Document (*.pdf)"));
    }
    if (!self || savePath.isEmpty()) return;
    if (m_sidecarBusy || !m_hasScore) return;
    if (!savePath.endsWith(QStringLiteral(".pdf"), Qt::CaseInsensitive)) {
        savePath += QStringLiteral(".pdf");
    }
    const int revision = m_scoreRevision;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法导出临时乐谱数据"), QStringLiteral("Failed to export temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在生成打击乐排兵与定音鼓调音单 PDF…"), QStringLiteral("Generating Percussion & Timpani Assignment Sheet PDF…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> sidecarGuard(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!sidecarGuard) { QFile::remove(xmlPath); return; }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱数据"), QStringLiteral("Cannot read temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    QHttpPart cp;
    cp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"min_changeover_bars\""));
    cp.setBody(QByteArray::number(chg));
    multiPart->append(cp);

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/percussion-plan-pdf")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, savePath, revision]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("导出期间总谱已更改，请重试"), QStringLiteral("Score changed during export. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (!dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("未返回有效的打击乐排兵单 PDF 链接"), QStringLiteral("Missing percussion PDF URL"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QNetworkRequest dlReq(QUrl(sidecarBaseUrl() + dlUrl));
        dlReq.setTransferTimeout(60000);
        QNetworkReply* dl = m_nam->get(dlReq);
        connect(dl, &QNetworkReply::finished, this, [this, dl, savePath, revision, meta]() {
            const int httpStatus = dl->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
            const QByteArray pdfBytes = dl->readAll();
            const auto dlErr = dl->error();
            const QString dlErrStr = dl->errorString();
            dl->deleteLater();
            m_sidecarBusy = false;
            if (revision != m_scoreRevision) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("导出期间总谱已更改，请重试"), QStringLiteral("Score changed during export. Retry."));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (dlErr != QNetworkReply::NoError || httpStatus != 200 || !completeScorePdf(pdfBytes)) {
                m_sidecarMessage.clear();
                m_sidecarError = (dlErr != QNetworkReply::NoError && !dlErrStr.isEmpty())
                    ? dlErrStr
                    : QStringLiteral("Percussion assignment PDF download failed");
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            QSaveFile out(savePath);
            if (!out.open(QIODevice::WriteOnly) || out.write(pdfBytes) != pdfBytes.size() || !out.commit()) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("无法写入打击乐排兵单 PDF 文件"), QStringLiteral("Failed to write percussion PDF"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (!meta.isEmpty()) {
                m_percussionReport = meta.toVariantMap();
            }
            const QString msg = trText(QStringLiteral("已导出打击乐排兵与定音鼓调音单：%1"), QStringLiteral("Exported Percussion Assignment Sheet: %1")).arg(QFileInfo(savePath).fileName());
            m_sidecarMessage = msg;
            setStatusBanner(msg);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        });
    });
}

void GracefulMelodyController::runConductorRoadmapOnCurrent(int longUnmarkedGap)
{
    if (m_sidecarBusy) return;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const int gap = qBound(8, longUnmarkedGap, 128);
    const int revision = m_scoreRevision;
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在分析指挥总谱结构、真实演出时长与排练隐患…"), QStringLiteral("Analyzing Conductor Structural Roadmap, timing & podium hazards…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> self(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱数据"), QStringLiteral("Cannot read temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    QHttpPart gp;
    gp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"long_unmarked_gap\""));
    gp.setBody(QByteArray::number(gap));
    multiPart->append(gp);

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/conductor-roadmap")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, revision]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);
        m_sidecarBusy = false;

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("分析期间总谱已更改，请重试"), QStringLiteral("Score changed. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        m_conductorRoadmapReport = obj.toVariantMap();
        const QString sum = isZhLang() ? obj.value(QStringLiteral("summary_zh")).toString()
                                       : obj.value(QStringLiteral("summary_en")).toString();
        m_sidecarMessage = sum;
        setStatusBanner(sum);
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
    });
}

void GracefulMelodyController::runExportConductorRoadmapPdfOnCurrent(int longUnmarkedGap)
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const int gap = qBound(8, longUnmarkedGap, 128);
    QString baseName = m_scoreTitle.trimmed().isEmpty() ? QStringLiteral("score") : m_scoreTitle.trimmed();
    baseName.replace(QRegularExpression(QStringLiteral("[\\\\/:*?\"<>|]")), QStringLiteral("_"));
    QString savePath;
    QPointer<GracefulMelodyController> self(this);
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        savePath = userExportsDir() + QStringLiteral("/selftest_conductor_roadmap.pdf");
    } else {
        savePath = pickSaveFile(
            trText(QStringLiteral("导出指挥结构与时长蓝图 (PDF)"), QStringLiteral("Export Conductor Structural & Timing Blueprint (PDF)")),
            QStringLiteral("%1_conductor_roadmap.pdf").arg(baseName),
            QStringLiteral("PDF Document (*.pdf)"));
    }
    if (!self || savePath.isEmpty()) return;
    if (m_sidecarBusy || !m_hasScore) return;
    if (!savePath.endsWith(QStringLiteral(".pdf"), Qt::CaseInsensitive)) {
        savePath += QStringLiteral(".pdf");
    }
    const int revision = m_scoreRevision;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法导出临时乐谱数据"), QStringLiteral("Failed to export temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在生成指挥结构与排练时长蓝图 PDF…"), QStringLiteral("Generating Conductor Structural & Timing Blueprint PDF…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱数据"), QStringLiteral("Cannot read temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    QHttpPart gp;
    gp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"long_unmarked_gap\""));
    gp.setBody(QByteArray::number(gap));
    multiPart->append(gp);

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/conductor-roadmap-pdf")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, savePath, revision]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("导出期间总谱已更改，请重试"), QStringLiteral("Score changed during export. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (!dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("未返回有效的指挥结构蓝图 PDF 链接"), QStringLiteral("Missing conductor roadmap PDF URL"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QNetworkRequest dlReq(QUrl(sidecarBaseUrl() + dlUrl));
        dlReq.setTransferTimeout(60000);
        QNetworkReply* dl = m_nam->get(dlReq);
        connect(dl, &QNetworkReply::finished, this, [this, dl, savePath, revision, meta]() {
            const int httpStatus = dl->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
            const QByteArray pdfBytes = dl->readAll();
            const auto dlErr = dl->error();
            const QString dlErrStr = dl->errorString();
            dl->deleteLater();
            m_sidecarBusy = false;
            if (revision != m_scoreRevision) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("导出期间总谱已更改，请重试"), QStringLiteral("Score changed during export. Retry."));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (dlErr != QNetworkReply::NoError || httpStatus != 200 || !completeScorePdf(pdfBytes)) {
                m_sidecarMessage.clear();
                m_sidecarError = (dlErr != QNetworkReply::NoError && !dlErrStr.isEmpty())
                    ? dlErrStr
                    : QStringLiteral("Conductor roadmap PDF download failed");
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            QSaveFile out(savePath);
            if (!out.open(QIODevice::WriteOnly) || out.write(pdfBytes) != pdfBytes.size() || !out.commit()) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("无法写入指挥结构蓝图 PDF 文件"), QStringLiteral("Failed to write conductor roadmap PDF"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (!meta.isEmpty()) {
                m_conductorRoadmapReport = meta.toVariantMap();
            }
            const QString msg = trText(QStringLiteral("已导出指挥结构与排练时长蓝图：%1"), QStringLiteral("Exported Conductor Structural Blueprint: %1")).arg(QFileInfo(savePath).fileName());
            m_sidecarMessage = msg;
            setStatusBanner(msg);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        });
    });
}

void GracefulMelodyController::runAuditStringBowingsOnCurrent(bool autoFixArco, bool inPlace)
{
    if (m_sidecarBusy) return;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const int revision = m_scoreRevision;
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = isZhLang()
        ? (autoFixArco ? QStringLiteral("正在体检弦乐弓法并自动补全遗漏的 arco 标记…")
                       : QStringLiteral("正在体检弦乐群弓法、pizz./arco 冲突与弱音器闭环…"))
        : (autoFixArco ? QStringLiteral("Auditing string bowings & auto-inserting missing arco…")
                       : QStringLiteral("Auditing string bowings, pizz./arco & mute closure…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> self(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        clearPendingReports();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        clearPendingReports();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱数据"), QStringLiteral("Cannot read temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    QHttpPart ap;
    ap.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"auto_fix_dangling_arco\""));
    ap.setBody(autoFixArco ? "true" : "false");
    multiPart->append(ap);

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/audit-bowings")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, revision, autoFixArco, effInPlace]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = trText(QStringLiteral("体检期间总谱已更改，请重试"), QStringLiteral("Score changed. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).isObject() ? obj.value(QStringLiteral("meta")).toObject() : obj;
        const int fixedCnt = meta.value(QStringLiteral("arco_auto_inserted")).toInt(
            meta.value(QStringLiteral("arco_auto_fixed")).toInt(0));
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (autoFixArco && fixedCnt > 0 && dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            clearPendingReports();
            m_pendingBowingAuditReport = meta.toVariantMap();
            QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();
            if (jid.isEmpty()) jid = QUuid::createUuid().toString(QUuid::Id128).left(8);
            const QString lbl = trText(QStringLiteral("补全弦乐遗漏 arco（%1 处）"), QStringLiteral("Auto-Fix Missing arco (%1)")).arg(fixedCnt);
            downloadSidecarArtifactAndOpen(dlUrl, QStringLiteral("arco_fixed_%1.musicxml").arg(jid), true, revision, effInPlace, lbl);
            return;
        }
        m_sidecarBusy = false;
        m_bowingAuditReport = meta.toVariantMap();
        const QString sum = isZhLang() ? meta.value(QStringLiteral("summary_zh")).toString()
                                       : meta.value(QStringLiteral("summary_en")).toString();
        m_sidecarMessage = sum;
        setStatusBanner(sum);
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
    });
}

void GracefulMelodyController::runSimplifyEnharmonicsOnCurrent(bool preferFlatsAtSix, bool inPlace)
{
    QList<QPair<QString, QString>> fields{
        { QStringLiteral("prefer_flats_at_six"), preferFlatsAtSix ? QStringLiteral("true") : QStringLiteral("false") },
        { QStringLiteral("simplify_double_accidentals"), QStringLiteral("true") },
        { QStringLiteral("simplify_white_key_enharmonics"), QStringLiteral("true") },
    };
    const bool zh = isZhLang();
    postScoreTransformInPlace(
        QStringLiteral("/api/score/simplify-enharmonics"), fields,
        QStringLiteral("正在执行乐团等音与极端调号无损简化（实音 100% 不变）…"),
        QStringLiteral("Simplifying extreme key signatures & awkward enharmonics (MIDI-invariant)…"),
        QStringLiteral("enharmonic"),
        [zh](const QJsonObject& m) {
            const int k = m.value(QStringLiteral("keys_simplified")).toInt(0);
            const int n = m.value(QStringLiteral("notes_respelled")).toInt(0);
            return zh ? QStringLiteral("等音与极端调号简化（调号%1 / 改拼%2音）").arg(k).arg(n)
                      : QStringLiteral("Enharmonic Simplify (%1 keys, %2 notes)").arg(k).arg(n);
        },
        inPlace);
}

void GracefulMelodyController::runAuditPlayabilityOnCurrent(double maxWindBreathBeats, bool autoInsertBreaths, bool inPlace)
{
    if (m_sidecarBusy) return;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const double beats = qBound(4.0, maxWindBreathBeats, 64.0);
    const int revision = m_scoreRevision;
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = isZhLang()
        ? (autoInsertBreaths ? QStringLiteral("正在质检交响音域并自动在管乐长乐句插入换气记号…")
                             : QStringLiteral("正在按实音 MIDI 核查全团乐器音域与管乐呼吸窗口…"))
        : (autoInsertBreaths ? QStringLiteral("Auditing orchestral range & inserting wind/brass breath marks…")
                             : QStringLiteral("Auditing orchestral range & wind/brass breath windows…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> self(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        clearPendingReports();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        clearPendingReports();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱数据"), QStringLiteral("Cannot read temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    QHttpPart bp;
    bp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"max_wind_breath_beats\""));
    bp.setBody(QByteArray::number(beats, 'f', 1));
    multiPart->append(bp);
    QHttpPart ap;
    ap.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"auto_insert_breaths\""));
    ap.setBody(autoInsertBreaths ? "true" : "false");
    multiPart->append(ap);

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/audit-playability")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, revision, autoInsertBreaths, effInPlace]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = trText(QStringLiteral("质检期间总谱已更改，请重试"), QStringLiteral("Score changed. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).isObject() ? obj.value(QStringLiteral("meta")).toObject() : obj;
        const int inserted = meta.value(QStringLiteral("breaths_inserted")).toInt(0);
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (autoInsertBreaths && inserted > 0 && dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            clearPendingReports();
            m_pendingPlayabilityReport = meta.toVariantMap();
            QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();
            if (jid.isEmpty()) jid = QUuid::createUuid().toString(QUuid::Id128).left(8);
            const QString lbl = trText(QStringLiteral("自动插入管乐换气记号（%1 处）"), QStringLiteral("Insert Wind Breath Marks (%1)")).arg(inserted);
            downloadSidecarArtifactAndOpen(dlUrl, QStringLiteral("breaths_%1.musicxml").arg(jid), true, revision, effInPlace, lbl);
            return;
        }
        m_sidecarBusy = false;
        m_playabilityReport = meta.toVariantMap();
        const QString sum = isZhLang() ? meta.value(QStringLiteral("summary_zh")).toString()
                                       : meta.value(QStringLiteral("summary_en")).toString();
        m_sidecarMessage = sum;
        setStatusBanner(sum);
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
    });
}

void GracefulMelodyController::runBackpropPartToScoreOnCurrent(
    const QString& partFilePath, const QString& targetPartId, const QString& syncScope, bool tagRehearsalLayer, bool inPlace)
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子总谱"), QStringLiteral("Open an electronic full score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString pPath = partFilePath.trimmed();
    if (pPath.isEmpty() || !QFileInfo::exists(pPath)) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请选择有效的分谱 MusicXML 文件"), QStringLiteral("Select a valid part MusicXML file"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString scope = (syncScope == QStringLiteral("bowings_and_articulations") || syncScope == QStringLiteral("full_with_pitches"))
        ? syncScope
        : QStringLiteral("bowings_and_dynamics");
    const int revision = m_scoreRevision;
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法导出临时总谱数据"), QStringLiteral("Failed to export temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在将分谱修订按移调实音安全回写至总谱…"), QStringLiteral("Back-propagating part edits safely into Full Score…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> self(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        clearPendingReports();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* fScore = new QFile(xmlPath, multiPart);
    auto* fPart = new QFile(pPath, multiPart);
    if (!fScore->open(QIODevice::ReadOnly) || !fPart->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        clearPendingReports();
        m_sidecarError = trText(QStringLiteral("无法读取总谱或分谱文件"), QStringLiteral("Cannot read score or part file"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart p1;
    p1.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"score_file\"; filename=\"full_score.musicxml\""));
    p1.setBodyDevice(fScore);
    multiPart->append(p1);
    QHttpPart p2;
    p2.setRawHeader("Content-Disposition", makeFileDisposition(QStringLiteral("part_file"), pPath));
    p2.setBodyDevice(fPart);
    multiPart->append(p2);
    for (const auto& kv : QList<QPair<QString, QString>>{
             { QStringLiteral("target_part_id"), targetPartId.trimmed() },
             { QStringLiteral("sync_scope"), scope },
             { QStringLiteral("tag_rehearsal_layer"), tagRehearsalLayer ? QStringLiteral("true") : QStringLiteral("false") },
         }) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(kv.first));
        p.setBody(kv.second.toUtf8());
        multiPart->append(p);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/backprop-part")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, fScore = QPointer<QFile>(fScore), fPart = QPointer<QFile>(fPart), xmlPath, revision, effInPlace]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (fScore) fScore->close();
        if (fPart) fPart->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = trText(QStringLiteral("回写期间总谱已更改，请重试"), QStringLiteral("Score changed. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const int updatedBars = meta.value(QStringLiteral("measures_updated")).toInt(0);
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (updatedBars <= 0 || !dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            m_sidecarBusy = false;
            clearPendingReports();
            m_backpropReport = meta.toVariantMap();
            const QString sum = isZhLang() ? meta.value(QStringLiteral("summary_zh")).toString()
                                           : meta.value(QStringLiteral("summary_en")).toString();
            m_sidecarMessage = sum;
            setStatusBanner(sum);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        clearPendingReports();
        m_pendingBackpropReport = meta.toVariantMap();
        QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();
        if (jid.isEmpty()) jid = QUuid::createUuid().toString(QUuid::Id128).left(8);
        const QString pName = meta.value(QStringLiteral("target_part_name")).toString();
        const QString lbl = trText(QStringLiteral("分谱回写总谱（%1 · %2小节）"), QStringLiteral("Part Back-Prop (%1, %2 bars)")).arg(pName).arg(updatedBars);
        downloadSidecarArtifactAndOpen(dlUrl, QStringLiteral("backprop_%1.musicxml").arg(jid), true, revision, effInPlace, lbl);
    });
}

void GracefulMelodyController::runExportConcertProgramPdf(
    const QStringList& filePaths, const QString& programTitle, int intermissionAfter, int intermissionMinutes, const QString& rosterPreset)
{
    if (m_sidecarBusy) return;
    QStringList validFiles;
    for (const QString& fp : filePaths) {
        const QString c = fp.trimmed();
        if (!c.isEmpty() && QFileInfo::exists(c)) validFiles.append(c);
    }
    if (validFiles.isEmpty() || validFiles.size() > 24) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请选择 1 到 24 份曲目 MusicXML 文件"), QStringLiteral("Select 1 to 24 MusicXML works"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString titleClean = programTitle.trimmed().isEmpty() ? QStringLiteral("Subscription Concert Program") : programTitle.trimmed();
    const QString ros = rosterPreset.trimmed().isEmpty() ? QStringLiteral("classical_12_10_8_8_6") : rosterPreset.trimmed().toLower();
    const int interMin = qBound(0, intermissionMinutes, 60);
    const int interAfter = qBound(0, intermissionAfter, validFiles.size());

    QString savePath;
    QPointer<GracefulMelodyController> self(this);
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        savePath = userExportsDir() + QStringLiteral("/selftest_concert_program.pdf");
    } else {
        savePath = pickSaveFile(
            trText(QStringLiteral("导出音乐会总节目单与换场矩阵 (PDF)"), QStringLiteral("Export Concert Program & Stage Changeover Matrix (PDF)")),
            QStringLiteral("concert_program_changeover.pdf"),
            QStringLiteral("PDF Document (*.pdf)"));
    }
    if (!self || savePath.isEmpty()) return;
    if (m_sidecarBusy) return;
    if (!savePath.endsWith(QStringLiteral(".pdf"), Qt::CaseInsensitive)) {
        savePath += QStringLiteral(".pdf");
    }

    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在汇总 %1 部作品的音乐会总时长与舞台换场矩阵 PDF…"), QStringLiteral("Building %1-work Concert Program & Changeover Matrix PDF…")).arg(validFiles.size());
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!self) return;
    if (!sidecarOk) {
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    QList<QPointer<QFile>> openFiles;
    for (const QString& fp : validFiles) {
        auto* f = new QFile(fp, multiPart);
        if (!f->open(QIODevice::ReadOnly)) {
            delete multiPart;
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("无法读取曲目文件：%1"), QStringLiteral("Cannot read work file: %1")).arg(QFileInfo(fp).fileName());
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QHttpPart p;
        p.setRawHeader("Content-Disposition", makeFileDisposition(QStringLiteral("files"), fp));
        p.setBodyDevice(f);
        multiPart->append(p);
        openFiles.append(QPointer<QFile>(f));
    }
    for (const auto& kv : QList<QPair<QString, QString>>{
             { QStringLiteral("program_title"), titleClean },
             { QStringLiteral("intermission_after_index"), QString::number(interAfter) },
             { QStringLiteral("intermission_minutes"), QString::number(interMin) },
             { QStringLiteral("roster_preset"), ros },
         }) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(kv.first));
        p.setBody(kv.second.toUtf8());
        multiPart->append(p);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/concert-program-pdf")));
    req.setTransferTimeout(120000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, openFiles, savePath]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        for (const auto& fp : openFiles) {
            if (fp) fp->close();
        }
        reply->deleteLater();

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (!dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("未返回有效的音乐会总节目单 PDF 链接"), QStringLiteral("Missing concert program PDF URL"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QNetworkRequest dlReq(QUrl(sidecarBaseUrl() + dlUrl));
        dlReq.setTransferTimeout(60000);
        QNetworkReply* dl = m_nam->get(dlReq);
        connect(dl, &QNetworkReply::finished, this, [this, dl, savePath, meta]() {
            const int httpStatus = dl->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
            const QByteArray pdfBytes = dl->readAll();
            const auto dlErr = dl->error();
            const QString dlErrStr = dl->errorString();
            dl->deleteLater();
            m_sidecarBusy = false;
            if (dlErr != QNetworkReply::NoError || httpStatus != 200 || !completeScorePdf(pdfBytes)) {
                m_sidecarMessage.clear();
                m_sidecarError = (dlErr != QNetworkReply::NoError && !dlErrStr.isEmpty())
                    ? dlErrStr
                    : QStringLiteral("Concert program PDF download failed");
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            QSaveFile out(savePath);
            if (!out.open(QIODevice::WriteOnly) || out.write(pdfBytes) != pdfBytes.size() || !out.commit()) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("无法写入音乐会总节目单 PDF 文件"), QStringLiteral("Failed to write concert program PDF"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (!meta.isEmpty()) {
                m_concertProgramReport = meta.toVariantMap();
            }
            const QString msg = trText(QStringLiteral("已导出音乐会总节目单与舞台换场矩阵：%1"), QStringLiteral("Exported Concert Program & Changeover Matrix: %1")).arg(QFileInfo(savePath).fileName());
            m_sidecarMessage = msg;
            setStatusBanner(msg);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        });
    });
}

void GracefulMelodyController::runAuditDoublingMutesOnCurrent(bool autoInsertPrepCues, bool tagRehearsalLayer, bool inPlace)
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const int revision = m_scoreRevision;
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法导出临时乐谱数据"), QStringLiteral("Failed to export temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = isZhLang()
        ? (autoInsertPrepCues ? QStringLiteral("正在核查换乐器/弱音器切换窗口并插入预备提示…") : QStringLiteral("正在核查木管换乐器与铜管/弦乐弱音器切换时长…"))
        : (autoInsertPrepCues ? QStringLiteral("Auditing doubling/mute windows & inserting prep cues…") : QStringLiteral("Auditing woodwind doublings & brass/string mute gaps…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> self(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        clearPendingReports();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        clearPendingReports();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱"), QStringLiteral("Cannot read temporary score"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"score.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    for (const auto& kv : QList<QPair<QString, QString>>{
             { QStringLiteral("auto_insert_prep_cues"), autoInsertPrepCues ? QStringLiteral("true") : QStringLiteral("false") },
             { QStringLiteral("tag_rehearsal_layer"), tagRehearsalLayer ? QStringLiteral("true") : QStringLiteral("false") },
         }) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(kv.first));
        p.setBody(kv.second.toUtf8());
        multiPart->append(p);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/audit-doubling-mutes")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, revision, autoInsertPrepCues, effInPlace]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = trText(QStringLiteral("质检期间乐谱已更改，请重试"), QStringLiteral("Score changed. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).isObject() ? obj.value(QStringLiteral("meta")).toObject() : obj;
        const int inserted = meta.value(QStringLiteral("prep_cues_inserted")).toInt(0);
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (autoInsertPrepCues && inserted > 0 && dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            clearPendingReports();
            m_pendingDoublingMuteReport = meta.toVariantMap();
            QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();
            if (jid.isEmpty()) jid = QUuid::createUuid().toString(QUuid::Id128).left(8);
            const QString lbl = trText(QStringLiteral("自动插入换乐器/弱音器预备提示（%1 处）"), QStringLiteral("Insert Doubling/Mute Prep Cues (%1)")).arg(inserted);
            downloadSidecarArtifactAndOpen(dlUrl, QStringLiteral("prep_cues_%1.musicxml").arg(jid), true, revision, effInPlace, lbl);
            return;
        }
        m_sidecarBusy = false;
        m_doublingMuteReport = meta.toVariantMap();
        const QString sum = isZhLang() ? meta.value(QStringLiteral("summary_zh")).toString()
                                       : meta.value(QStringLiteral("summary_en")).toString();
        m_sidecarMessage = sum;
        setStatusBanner(sum);
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
    });
}

void GracefulMelodyController::runExportDoublingMutePdfOnCurrent()
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QString baseName = m_scoreTitle.trimmed().isEmpty() ? QStringLiteral("score") : m_scoreTitle.trimmed();
    baseName.replace(QRegularExpression(QStringLiteral("[\\\\/:*?\"<>|]")), QStringLiteral("_"));
    QString savePath;
    QPointer<GracefulMelodyController> self(this);
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        savePath = userExportsDir() + QStringLiteral("/selftest_doubling_mute_sheet.pdf");
    } else {
        savePath = pickSaveFile(
            trText(QStringLiteral("导出换乐器与弱音器切换提示单 (PDF)"), QStringLiteral("Export Doubling & Mute Cue Sheet (PDF)")),
            QStringLiteral("%1_doubling_mute_sheet.pdf").arg(baseName),
            QStringLiteral("PDF Document (*.pdf)"));
    }
    if (!self || savePath.isEmpty()) return;
    if (m_sidecarBusy || !m_hasScore) return;
    if (!savePath.endsWith(QStringLiteral(".pdf"), Qt::CaseInsensitive)) savePath += QStringLiteral(".pdf");
    const int revision = m_scoreRevision;

    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarError = trText(QStringLiteral("无法导出临时乐谱数据"), QStringLiteral("Failed to export temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在生成换乐器与弱音器切换提示单 PDF…"), QStringLiteral("Generating Doubling & Mute Cue Sheet PDF…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱"), QStringLiteral("Cannot read temporary score"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"score.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/doubling-mute-pdf")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, savePath, revision]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (!dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("未返回有效的切换提示单 PDF 链接"), QStringLiteral("Missing doubling/mute PDF URL"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QNetworkRequest dlReq(QUrl(sidecarBaseUrl() + dlUrl));
        dlReq.setTransferTimeout(60000);
        QNetworkReply* dl = m_nam->get(dlReq);
        connect(dl, &QNetworkReply::finished, this, [this, dl, savePath, meta, revision]() {
            const int httpStatus = dl->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
            const QByteArray pdfBytes = dl->readAll();
            const auto dlErr = dl->error();
            const QString dlErrStr = dl->errorString();
            dl->deleteLater();
            m_sidecarBusy = false;
            if (dlErr != QNetworkReply::NoError || httpStatus != 200 || !completeScorePdf(pdfBytes)) {
                m_sidecarMessage.clear();
                m_sidecarError = (dlErr != QNetworkReply::NoError && !dlErrStr.isEmpty()) ? dlErrStr : QStringLiteral("Doubling/mute PDF download failed");
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            QSaveFile out(savePath);
            if (!out.open(QIODevice::WriteOnly) || out.write(pdfBytes) != pdfBytes.size() || !out.commit()) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("无法写入切换提示单 PDF 文件"), QStringLiteral("Failed to write doubling/mute PDF"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (revision == m_scoreRevision && !meta.isEmpty()) m_doublingMuteReport = meta.toVariantMap();
            const QString msg = trText(QStringLiteral("已导出换乐器与弱音器切换提示单：%1"), QStringLiteral("Exported Doubling & Mute Cue Sheet: %1")).arg(QFileInfo(savePath).fileName());
            m_sidecarMessage = msg;
            setStatusBanner(msg);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        });
    });
}

void GracefulMelodyController::runApplyErrataFixesOnCurrent(
    const QString& referenceScorePath, const QString& targetPartId, const QString& categories, bool tagRehearsalLayer, bool inPlace)
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份待修复的电子分谱"), QStringLiteral("Open an electronic part score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString sPath = referenceScorePath.trimmed();
    if (sPath.isEmpty() || !QFileInfo::exists(sPath)) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请选择有效的权威总谱 MusicXML 文件"), QStringLiteral("Select a valid authoritative Full Score MusicXML file"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const int revision = m_scoreRevision;
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
    const QString partXmlPath = exportCurrentScoreTempXml();
    if (partXmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法导出临时分谱数据"), QStringLiteral("Failed to export temporary part XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在依据权威总谱一键修复分谱勘误（排练号/拍号/移调调号/速度/力度）…"), QStringLiteral("Auto-applying authoritative Full Score errata fixes to current part…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> self(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!self) {
        QFile::remove(partXmlPath);
        return;
    }
    if (!sidecarOk) {
        QFile::remove(partXmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        clearPendingReports();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* fScore = new QFile(sPath, multiPart);
    auto* fPart = new QFile(partXmlPath, multiPart);
    if (!fScore->open(QIODevice::ReadOnly) || !fPart->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(partXmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        clearPendingReports();
        m_sidecarError = trText(QStringLiteral("无法读取总谱或当前分谱文件"), QStringLiteral("Cannot read score or part file"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart p1;
    p1.setRawHeader("Content-Disposition", makeFileDisposition(QStringLiteral("score_file"), sPath));
    p1.setBodyDevice(fScore);
    multiPart->append(p1);
    QHttpPart p2;
    p2.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"part_file\"; filename=\"current_part.musicxml\""));
    p2.setBodyDevice(fPart);
    multiPart->append(p2);
    for (const auto& kv : QList<QPair<QString, QString>>{
             { QStringLiteral("target_part_id"), targetPartId.trimmed() },
             { QStringLiteral("categories"), categories.trimmed().isEmpty() ? QStringLiteral("rehearsal_mark,time_signature,key_signature,tempo,dynamics") : categories.trimmed() },
             { QStringLiteral("tag_rehearsal_layer"), tagRehearsalLayer ? QStringLiteral("true") : QStringLiteral("false") },
         }) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(kv.first));
        p.setBody(kv.second.toUtf8());
        multiPart->append(p);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/apply-errata-fixes")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, fScore = QPointer<QFile>(fScore), fPart = QPointer<QFile>(fPart), partXmlPath, revision, effInPlace]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (fScore) fScore->close();
        if (fPart) fPart->close();
        reply->deleteLater();
        QFile::remove(partXmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = trText(QStringLiteral("修复期间乐谱已更改，请重试"), QStringLiteral("Score changed. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const int totalFixes = meta.value(QStringLiteral("total_fixes_applied")).toInt(0);
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (totalFixes <= 0 || !dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            m_sidecarBusy = false;
            clearPendingReports();
            m_errataFixReport = meta.toVariantMap();
            const QString sum = isZhLang() ? meta.value(QStringLiteral("summary_zh")).toString()
                                           : meta.value(QStringLiteral("summary_en")).toString();
            m_sidecarMessage = sum;
            setStatusBanner(sum);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        clearPendingReports();
        m_pendingErrataFixReport = meta.toVariantMap();
        QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();
        if (jid.isEmpty()) jid = QUuid::createUuid().toString(QUuid::Id128).left(8);
        const QString lbl = trText(QStringLiteral("总谱勘误一键修复（%1 项）"), QStringLiteral("Apply Score Errata Fixes (%1)")).arg(totalFixes);
        downloadSidecarArtifactAndOpen(dlUrl, QStringLiteral("errata_fixed_%1.musicxml").arg(jid), true, revision, effInPlace, lbl);
    });
}

void GracefulMelodyController::runExportClickTrackMidiOnCurrent(int countInBars, bool compoundSubdivision, bool expandRepeats)
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const int ci = qBound(0, countInBars, 4);
    QString baseName = m_scoreTitle.trimmed().isEmpty() ? QStringLiteral("score") : m_scoreTitle.trimmed();
    baseName.replace(QRegularExpression(QStringLiteral("[\\\\/:*?\"<>|]")), QStringLiteral("_"));
    QString savePath;
    QPointer<GracefulMelodyController> self(this);
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        savePath = userExportsDir() + QStringLiteral("/selftest_click_track.mid");
    } else {
        savePath = pickSaveFile(
            trText(QStringLiteral("导出指挥排练节拍轨与速度映射 (MIDI)"), QStringLiteral("Export Conductor Rehearsal Click-Track & Tempo-Map (MIDI)")),
            QStringLiteral("%1_click_track.mid").arg(baseName),
            QStringLiteral("Standard MIDI File (*.mid)"));
    }
    if (!self || savePath.isEmpty()) return;
    if (m_sidecarBusy || !m_hasScore) return;
    if (!savePath.endsWith(QStringLiteral(".mid"), Qt::CaseInsensitive) && !savePath.endsWith(QStringLiteral(".midi"), Qt::CaseInsensitive)) {
        savePath += QStringLiteral(".mid");
    }
    const int revision = m_scoreRevision;

    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarError = trText(QStringLiteral("无法导出临时乐谱数据"), QStringLiteral("Failed to export temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在按真实反复结构生成排练节拍轨与排练号 MIDI…"), QStringLiteral("Generating Conductor Rehearsal Click-Track & Tempo-Map MIDI…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱"), QStringLiteral("Cannot read temporary score"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"score.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    for (const auto& kv : QList<QPair<QString, QString>>{
             { QStringLiteral("count_in_bars"), QString::number(ci) },
             { QStringLiteral("compound_subdivision"), compoundSubdivision ? QStringLiteral("true") : QStringLiteral("false") },
             { QStringLiteral("expand_repeats"), expandRepeats ? QStringLiteral("true") : QStringLiteral("false") },
         }) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(kv.first));
        p.setBody(kv.second.toUtf8());
        multiPart->append(p);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/rehearsal-click-track")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, savePath, revision]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (!dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("未返回有效的排练节拍轨 MIDI 链接"), QStringLiteral("Missing click-track MIDI URL"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QNetworkRequest dlReq(QUrl(sidecarBaseUrl() + dlUrl));
        dlReq.setTransferTimeout(60000);
        QNetworkReply* dl = m_nam->get(dlReq);
        connect(dl, &QNetworkReply::finished, this, [this, dl, savePath, meta, revision]() {
            const int httpStatus = dl->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
            const QByteArray midBytes = dl->readAll();
            const auto dlErr = dl->error();
            const QString dlErrStr = dl->errorString();
            dl->deleteLater();
            m_sidecarBusy = false;
            if (dlErr != QNetworkReply::NoError || httpStatus != 200 || !midBytes.startsWith("MThd")) {
                m_sidecarMessage.clear();
                m_sidecarError = (dlErr != QNetworkReply::NoError && !dlErrStr.isEmpty()) ? dlErrStr : QStringLiteral("Click-track MIDI download failed");
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            QSaveFile out(savePath);
            if (!out.open(QIODevice::WriteOnly) || out.write(midBytes) != midBytes.size() || !out.commit()) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("无法写入排练节拍轨 MIDI 文件"), QStringLiteral("Failed to write click-track MIDI"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (revision == m_scoreRevision && !meta.isEmpty()) m_clickTrackReport = meta.toVariantMap();
            const QString msg = trText(QStringLiteral("已导出指挥排练节拍轨 MIDI：%1"), QStringLiteral("Exported Rehearsal Click-Track MIDI: %1")).arg(QFileInfo(savePath).fileName());
            m_sidecarMessage = msg;
            setStatusBanner(msg);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        });
    });
}

void GracefulMelodyController::runOptimizeMultirestsOnCurrent(int minRestBars, int maxChunkBars, bool markTacet, bool inPlace)
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const int minR = qBound(2, minRestBars, 16);
    const int maxC = qBound(minR, maxChunkBars, 64);
    const int revision = m_scoreRevision;
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法导出临时乐谱数据"), QStringLiteral("Failed to export temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在重建指挥地标安全的多小节休止符与 TACET 标记…"), QStringLiteral("Rebuilding conductor-landmark-safe multi-measure rests & TACET…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> self(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        clearPendingReports();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        clearPendingReports();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱"), QStringLiteral("Cannot read temporary score"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"score.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    for (const auto& kv : QList<QPair<QString, QString>>{
             { QStringLiteral("min_rest_bars"), QString::number(minR) },
             { QStringLiteral("max_chunk_bars"), QString::number(maxC) },
             { QStringLiteral("mark_tacet"), markTacet ? QStringLiteral("true") : QStringLiteral("false") },
         }) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(kv.first));
        p.setBody(kv.second.toUtf8());
        multiPart->append(p);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/optimize-multirests")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, revision, effInPlace, markTacet]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (revision != m_scoreRevision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = trText(QStringLiteral("优化期间乐谱已更改，请重试"), QStringLiteral("Score changed. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const int created = meta.value(QStringLiteral("multirests_created")).toInt(0);
        const int repaired = meta.value(QStringLiteral("broken_multirests_fixed")).toInt(0);
        const int tacet = meta.value(QStringLiteral("tacet_count")).toInt(0);
        const bool changed = meta.value(QStringLiteral("changed")).toBool(created > 0 || repaired > 0 || (markTacet && tacet > 0));
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (!changed) {
            m_sidecarBusy = false;
            clearPendingReports();
            m_multirestReport = meta.toVariantMap();
            const QString sum = isZhLang() ? meta.value(QStringLiteral("summary_zh")).toString()
                                           : meta.value(QStringLiteral("summary_en")).toString();
            m_sidecarMessage = sum;
            setStatusBanner(sum);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        if (!dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            clearPendingReports();
            m_sidecarError = trText(QStringLiteral("未返回有效的多小节休止优化结果链接"), QStringLiteral("Missing optimized multirest score URL"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        clearPendingReports();
        m_pendingMultirestReport = meta.toVariantMap();
        QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();
        if (jid.isEmpty()) jid = QUuid::createUuid().toString(QUuid::Id128).left(8);
        const QString lbl = trText(QStringLiteral("多小节休止与 TACET 优化（%1 处）"), QStringLiteral("Optimize Multi-Measure Rests (%1)")).arg(created);
        downloadSidecarArtifactAndOpen(dlUrl, QStringLiteral("multirests_%1.musicxml").arg(jid), true, revision, effInPlace, lbl);
    });
}

void GracefulMelodyController::runExtractExcerptOnCurrent(
    int startBar, int endBar, const QString& partIdsCsv, bool preserveMeasureNumbers, const QString& excerptTitle, int leadInBars)
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const int revisionBeforeDialog = m_scoreRevision;
    const int totalB = std::max(1, m_measureCount);
    int rawSb = startBar;
    int rawEb = endBar;
    if (rawSb <= 0 && rawEb <= 0) {
        // Resolve directly from internal 1-based positional canvas selection (safe for m.0 pickups and non-1 start bars!)
        if (m_selectedStartBar > 0 && m_selectedEndBar >= m_selectedStartBar) {
            rawSb = m_selectedStartBar;
            rawEb = m_selectedEndBar;
        } else {
            rawSb = 1;
            rawEb = totalB;
        }
    }
    const int sb = qBound(1, rawSb > 0 ? rawSb : 1, totalB);
    const int eb = qBound(sb, rawEb > 0 ? rawEb : totalB, totalB);
    const int lead = qBound(0, leadInBars, 8);
    QString baseName = m_scoreTitle.trimmed().isEmpty() ? QStringLiteral("score") : m_scoreTitle.trimmed();
    baseName.replace(QRegularExpression(QStringLiteral("[\\\\/:*?\"<>|]")), QStringLiteral("_"));
    const int dispSb = m_barNumbers.value(sb - 1, sb);
    const int dispEb = m_barNumbers.value(eb - 1, eb);

    QString savePath;
    QPointer<GracefulMelodyController> self(this);
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        savePath = userExportsDir() + QStringLiteral("/selftest_excerpt.musicxml");
    } else {
        savePath = pickSaveFile(
            trText(QStringLiteral("导出考团/分声部排练选段 (MusicXML)"), QStringLiteral("Export Audition / Sectional Excerpt (MusicXML)")),
            QStringLiteral("%1_excerpt_m%2_%3.musicxml").arg(baseName).arg(dispSb).arg(dispEb),
            QStringLiteral("MusicXML Score (*.musicxml)"));
    }
    if (!self || savePath.isEmpty()) return;
    if (m_sidecarBusy || !m_hasScore) return;
    if (revisionBeforeDialog != m_scoreRevision) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("选择路径期间乐谱已变更，请重新抽离选段"), QStringLiteral("Score changed while choosing output path. Retry excerpt extraction."));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!savePath.endsWith(QStringLiteral(".musicxml"), Qt::CaseInsensitive) && !savePath.endsWith(QStringLiteral(".xml"), Qt::CaseInsensitive)) {
        savePath += QStringLiteral(".musicxml");
    }
    const int revision = revisionBeforeDialog;

    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法导出临时乐谱数据"), QStringLiteral("Failed to export temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在无损抽离 m.%1–m.%2 乐队选段（自动继承调/拍/谱号/移调/速度并清理边界连线）…"), QStringLiteral("Extracting state-carrying excerpt m.%1–m.%2…")).arg(sb).arg(eb);
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱"), QStringLiteral("Cannot read temporary score"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"score.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    for (const auto& kv : QList<QPair<QString, QString>>{
             { QStringLiteral("start_bar"), QString::number(sb) },
             { QStringLiteral("end_bar"), QString::number(eb) },
             { QStringLiteral("part_ids"), partIdsCsv.trimmed() },
             { QStringLiteral("preserve_measure_numbers"), preserveMeasureNumbers ? QStringLiteral("true") : QStringLiteral("false") },
             { QStringLiteral("excerpt_title"), excerptTitle.trimmed() },
             { QStringLiteral("include_lead_in_bars"), QString::number(lead) },
         }) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(kv.first));
        p.setBody(kv.second.toUtf8());
        multiPart->append(p);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/extract-excerpt")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, savePath, revision]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (!dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("未返回有效的选段乐谱链接"), QStringLiteral("Missing excerpt score URL"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QNetworkRequest dlReq(QUrl(sidecarBaseUrl() + dlUrl));
        dlReq.setTransferTimeout(60000);
        QNetworkReply* dl = m_nam->get(dlReq);
        connect(dl, &QNetworkReply::finished, this, [this, dl, savePath, meta, revision]() {
            const int httpStatus = dl->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
            const QByteArray xmlBytes = dl->readAll();
            const auto dlErr = dl->error();
            const QString dlErrStr = dl->errorString();
            dl->deleteLater();
            m_sidecarBusy = false;
            if (dlErr != QNetworkReply::NoError || httpStatus != 200 || !readableScoreXml(xmlBytes)) {
                m_sidecarMessage.clear();
                m_sidecarError = (dlErr != QNetworkReply::NoError && !dlErrStr.isEmpty()) ? dlErrStr : QStringLiteral("Excerpt score download failed");
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            QSaveFile out(savePath);
            if (!out.open(QIODevice::WriteOnly) || out.write(xmlBytes) != xmlBytes.size() || !out.commit()) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("无法写入选段 MusicXML 文件"), QStringLiteral("Failed to write excerpt MusicXML"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (revision == m_scoreRevision && !meta.isEmpty()) {
                QVariantMap m = meta.toVariantMap();
                m[QStringLiteral("local_path")] = savePath;
                m_excerptReport = m;
            }
            const QString msg = trText(QStringLiteral("已导出考团/排练选段：%1"), QStringLiteral("Exported orchestral excerpt: %1")).arg(QFileInfo(savePath).fileName());
            m_sidecarMessage = msg;
            setStatusBanner(msg);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        });
    });
}

void GracefulMelodyController::runExportLibraryManifestPdfOnCurrent(const QString& rosterPreset, const QString& archiveCode, const QString& conductor)
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QString baseName = m_scoreTitle.trimmed().isEmpty() ? QStringLiteral("score") : m_scoreTitle.trimmed();
    baseName.replace(QRegularExpression(QStringLiteral("[\\\\/:*?\"<>|]")), QStringLiteral("_"));
    QString savePath;
    QPointer<GracefulMelodyController> self(this);
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        savePath = userExportsDir() + QStringLiteral("/selftest_library_manifest.pdf");
    } else {
        savePath = pickSaveFile(
            trText(QStringLiteral("导出谱库出入库清单 (A4 PDF)"), QStringLiteral("Export Library Inventory & Check-In/Out Manifest (PDF)")),
            QStringLiteral("%1_library_manifest.pdf").arg(baseName),
            QStringLiteral("PDF Document (*.pdf)"));
    }
    if (!self || savePath.isEmpty()) return;
    if (m_sidecarBusy || !m_hasScore) return;
    if (!savePath.endsWith(QStringLiteral(".pdf"), Qt::CaseInsensitive)) savePath += QStringLiteral(".pdf");
    const int revision = m_scoreRevision;

    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法导出临时乐谱数据"), QStringLiteral("Failed to export temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_tourArchiveReport.clear();
    m_sidecarMessage = trText(QStringLiteral("正在生成谱库出入库与谱夹清点单 PDF…"), QStringLiteral("Generating Orchestra Library Check-In/Out Manifest PDF…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱"), QStringLiteral("Cannot read temporary score"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"score.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    for (const auto& kv : QList<QPair<QString, QString>>{
             { QStringLiteral("roster_preset"), rosterPreset.trimmed().isEmpty() ? QStringLiteral("classical_12_10_8_8_6") : rosterPreset.trimmed() },
             { QStringLiteral("archive_code"), archiveCode.trimmed() },
             { QStringLiteral("conductor"), conductor.trimmed() },
         }) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(kv.first));
        p.setBody(kv.second.toUtf8());
        multiPart->append(p);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/library-manifest-pdf")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, savePath, revision]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (!dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("未返回有效的谱库清单 PDF 链接"), QStringLiteral("Missing library manifest PDF URL"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QNetworkRequest dlReq(QUrl(sidecarBaseUrl() + dlUrl));
        dlReq.setTransferTimeout(60000);
        QNetworkReply* dl = m_nam->get(dlReq);
        connect(dl, &QNetworkReply::finished, this, [this, dl, savePath, meta, revision]() {
            const int httpStatus = dl->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
            const QByteArray pdfBytes = dl->readAll();
            const auto dlErr = dl->error();
            const QString dlErrStr = dl->errorString();
            dl->deleteLater();
            m_sidecarBusy = false;
            if (dlErr != QNetworkReply::NoError || httpStatus != 200 || !completeScorePdf(pdfBytes)) {
                m_sidecarMessage.clear();
                m_sidecarError = (dlErr != QNetworkReply::NoError && !dlErrStr.isEmpty()) ? dlErrStr : QStringLiteral("Library manifest PDF download failed");
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            QSaveFile out(savePath);
            if (!out.open(QIODevice::WriteOnly) || out.write(pdfBytes) != pdfBytes.size() || !out.commit()) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("无法写入谱库清单 PDF 文件"), QStringLiteral("Failed to write library manifest PDF"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (revision == m_scoreRevision && !meta.isEmpty()) m_tourArchiveReport = meta.toVariantMap();
            const QString msg = trText(QStringLiteral("已导出谱库出入库清单 PDF：%1"), QStringLiteral("Exported Library Manifest PDF: %1")).arg(QFileInfo(savePath).fileName());
            m_sidecarMessage = msg;
            setStatusBanner(msg);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        });
    });
}

void GracefulMelodyController::runExportTourArchiveZipOnCurrent(
    const QString& rosterPreset, const QString& archiveCode, const QString& conductor, bool optimizeMultirests)
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QString baseName = m_scoreTitle.trimmed().isEmpty() ? QStringLiteral("score") : m_scoreTitle.trimmed();
    baseName.replace(QRegularExpression(QStringLiteral("[\\\\/:*?\"<>|]")), QStringLiteral("_"));
    QString savePath;
    QPointer<GracefulMelodyController> self(this);
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        savePath = userExportsDir() + QStringLiteral("/selftest_tour_archive.zip");
    } else {
        savePath = pickSaveFile(
            trText(QStringLiteral("打包巡演与谱库归档包 (ZIP)"), QStringLiteral("Export Orchestra Tour & Library Archive (ZIP)")),
            QStringLiteral("%1_tour_archive.zip").arg(baseName),
            QStringLiteral("ZIP Archive (*.zip)"));
    }
    if (!self || savePath.isEmpty()) return;
    if (m_sidecarBusy || !m_hasScore) return;
    if (!savePath.endsWith(QStringLiteral(".zip"), Qt::CaseInsensitive)) savePath += QStringLiteral(".zip");
    const int revision = m_scoreRevision;

    const QString xmlPath = exportCurrentScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法导出临时乐谱数据"), QStringLiteral("Failed to export temporary score XML"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_tourArchiveReport.clear();
    m_sidecarMessage = trText(QStringLiteral("正在打包巡演谱库归档 ZIP（总谱 + 全套优化分谱 + 清单 PDF + SHA-256 校验）…"), QStringLiteral("Building Orchestra Tour & Library Archive ZIP…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!self) {
        QFile::remove(xmlPath);
        return;
    }
    if (!sidecarOk) {
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法读取临时乐谱"), QStringLiteral("Cannot read temporary score"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"score.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    for (const auto& kv : QList<QPair<QString, QString>>{
             { QStringLiteral("roster_preset"), rosterPreset.trimmed().isEmpty() ? QStringLiteral("classical_12_10_8_8_6") : rosterPreset.trimmed() },
             { QStringLiteral("archive_code"), archiveCode.trimmed() },
             { QStringLiteral("conductor"), conductor.trimmed() },
             { QStringLiteral("optimize_multirests"), optimizeMultirests ? QStringLiteral("true") : QStringLiteral("false") },
         }) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(kv.first));
        p.setBody(kv.second.toUtf8());
        multiPart->append(p);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/tour-archive-zip")));
    req.setTransferTimeout(90000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), xmlPath, savePath, revision]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(xmlPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (!dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("未返回有效的巡演归档 ZIP 链接"), QStringLiteral("Missing tour archive ZIP URL"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QNetworkRequest dlReq(QUrl(sidecarBaseUrl() + dlUrl));
        dlReq.setTransferTimeout(90000);
        QNetworkReply* dl = m_nam->get(dlReq);
        connect(dl, &QNetworkReply::finished, this, [this, dl, savePath, meta, revision]() {
            const int httpStatus = dl->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
            const QByteArray zipBytes = dl->readAll();
            const auto dlErr = dl->error();
            const QString dlErrStr = dl->errorString();
            dl->deleteLater();
            m_sidecarBusy = false;
            if (dlErr != QNetworkReply::NoError || httpStatus != 200 || !zipBytes.startsWith("PK\x03\x04")) {
                m_sidecarMessage.clear();
                m_sidecarError = (dlErr != QNetworkReply::NoError && !dlErrStr.isEmpty()) ? dlErrStr : QStringLiteral("Tour archive ZIP download failed");
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            QSaveFile out(savePath);
            if (!out.open(QIODevice::WriteOnly) || out.write(zipBytes) != zipBytes.size() || !out.commit()) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("无法写入巡演归档 ZIP 文件"), QStringLiteral("Failed to write tour archive ZIP"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (revision == m_scoreRevision && !meta.isEmpty()) m_tourArchiveReport = meta.toVariantMap();
            const QString msg = trText(QStringLiteral("已打包巡演与谱库归档 ZIP：%1"), QStringLiteral("Exported Tour & Library Archive ZIP: %1")).arg(QFileInfo(savePath).fileName());
            m_sidecarMessage = msg;
            setStatusBanner(msg);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        });
    });
}

void GracefulMelodyController::runExportBookletPdfOnCurrent(const QString& preset, bool addFoldMarks)
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarError = trText(QStringLiteral("请先打开一份电子乐谱"), QStringLiteral("Open an electronic score first"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString pr = preset.trimmed().isEmpty() ? QStringLiteral("b4") : preset.trimmed().toLower();
    QString baseName = m_scoreTitle.trimmed().isEmpty() ? QStringLiteral("score") : m_scoreTitle.trimmed();
    baseName.replace(QRegularExpression(QStringLiteral("[\\\\/:*?\"<>|]")), QStringLiteral("_"));
    QString savePath;
    QPointer<GracefulMelodyController> self(this);
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        savePath = userExportsDir() + QStringLiteral("/selftest_booklet_%1.pdf").arg(pr);
    } else {
        savePath = pickSaveFile(
            trText(QStringLiteral("导出乐团双面骑马钉小册子 PDF"), QStringLiteral("Export Duplex Saddle-Stitch Booklet PDF")),
            QStringLiteral("%1_booklet_%2.pdf").arg(baseName, pr),
            QStringLiteral("PDF Document (*.pdf)"));
    }
    if (!self || savePath.isEmpty()) return;
    if (m_sidecarBusy || !m_hasScore) return;
    if (!pdfDestination(savePath)) {
        m_sidecarError = trText(QStringLiteral("请选择 .pdf 扩展名"), QStringLiteral("Use a .pdf extension"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    const QString tmpDir = QDir::tempPath() + QStringLiteral("/graceful_melody_live");
    QDir().mkpath(tmpDir);
    const QString srcPdfPath = tmpDir + QStringLiteral("/booklet_src_%1.pdf").arg(QUuid::createUuid().toString(QUuid::Id128).left(10));
    if (!exportCurrentScorePdfTo(srcPdfPath)) {
        m_sidecarError = trText(QStringLiteral("无法生成中间乐谱 PDF"), QStringLiteral("Failed to render score PDF"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在拼版生成双面骑马钉小册子 PDF（%1）…"), QStringLiteral("Imposing 2-up duplex booklet PDF (%1)…")).arg(pr.toUpper());
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> sidecarGuard(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!sidecarGuard) { QFile::remove(srcPdfPath); return; }
    if (!sidecarOk) {
        QFile::remove(srcPdfPath);
        m_sidecarBusy = false;
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new QFile(srcPdfPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(srcPdfPath);
        m_sidecarBusy = false;
        m_sidecarError = trText(QStringLiteral("无法读取中间 PDF 文件"), QStringLiteral("Cannot read temporary PDF"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"score.pdf\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    auto addField = [multiPart](const QString& name, const QString& value) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(name));
        p.setBody(value.toUtf8());
        multiPart->append(p);
    };
    addField(QStringLiteral("preset"), pr);
    addField(QStringLiteral("add_fold_marks"), addFoldMarks ? QStringLiteral("true") : QStringLiteral("false"));

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/export-booklet")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), srcPdfPath, savePath]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();
        QFile::remove(srcPdfPath);

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        const int sheets = meta.value(QStringLiteral("duplex_sheets")).toInt(0);
        const int padded = meta.value(QStringLiteral("padded_pages")).toInt(0);
        if (!dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            m_sidecarBusy = false;
            m_sidecarError = trText(QStringLiteral("未返回有效的小册子 PDF 链接"), QStringLiteral("Missing booklet PDF URL"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QNetworkRequest dlReq(QUrl(sidecarBaseUrl() + dlUrl));
        dlReq.setTransferTimeout(30000);
        QNetworkReply* dl = m_nam->get(dlReq);
        connect(dl, &QNetworkReply::finished, this, [this, dl, savePath, sheets, padded]() {
            const QByteArray pdfBytes = dl->readAll();
            const auto dErr = dl->error();
            dl->deleteLater();
            m_sidecarBusy = false;
            if (dErr != QNetworkReply::NoError || !completeScorePdf(pdfBytes) || !writeAtomic(savePath, pdfBytes)) {
                m_sidecarError = trText(QStringLiteral("保存骑马钉小册子 PDF 失败"), QStringLiteral("Failed to write booklet PDF"));
            } else {
                m_sidecarError.clear();
                m_sidecarMessage = trText(QStringLiteral("已导出骑马钉小册子 PDF（%1 张双面纸 · 共 %2 乐谱页）：%3"), QStringLiteral("Exported booklet PDF (%1 duplex sheets · %2 pages): %3")).arg(sheets).arg(padded).arg(QFileInfo(savePath).fileName());
                setStatusBanner(m_sidecarMessage);
                revealFileInExplorer(savePath);
            }
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        });
    });
}

void GracefulMelodyController::runBatchProcessQueue(
    const QStringList& filePaths, const QString& task, const QString& preset,
    const QString& targetInstrument, const QString& partId, const QString& referenceScorePath,
    bool keylessBrass, bool preserveKeylessBrass, int startPageNumber)
{
    if (m_sidecarBusy) return;
    if (startPageNumber < 1 || startPageNumber > 9999) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("起始页码必须介于 1 到 9999 之间"), QStringLiteral("startPageNumber must be between 1 and 9999"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (filePaths.isEmpty()) {
        m_sidecarError = trText(QStringLiteral("请先选择要批量处理的乐章文件"), QStringLiteral("Select movement files for batch processing"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    // R2-06: Strictly validate ALL batch input files upfront — never silently skip missing/unreadable files!
    QStringList validBatchFiles;
    QStringList badBatchFiles;
    for (const QString& fp : filePaths) {
        const QString c = fp.trimmed();
        const QFileInfo fi(c);
        if (c.isEmpty() || !fi.exists() || !fi.isFile() || !fi.isReadable() || fi.size() <= 0) {
            badBatchFiles.append(c.isEmpty() ? QStringLiteral("(empty)") : fi.fileName());
        } else {
            validBatchFiles.append(c);
        }
    }
    if (!badBatchFiles.isEmpty()) {
        m_sidecarError = trText(QStringLiteral("存在失效或不可读的批量输入文件，已中止处理：%1"), QStringLiteral("Missing or unreadable batch file(s) — aborted: %1")).arg(badBatchFiles.join(QStringLiteral(", ")));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString cleanTask = task.trimmed().isEmpty() ? QStringLiteral("concert_layout") : task.trimmed().toLower();
    QString tempRefXmlPath;
    QString effectiveRefPath = referenceScorePath.trimmed();
    if (cleanTask == QStringLiteral("errata_batch") && effectiveRefPath.isEmpty()) {
        if (!m_hasScore) {
            m_sidecarError = trText(QStringLiteral("批量勘误请先选择基准总谱，或在画布中打开总谱"), QStringLiteral("Select a reference full score or open one in canvas for batch errata"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        tempRefXmlPath = exportMasterScoreTempXml();
        if (tempRefXmlPath.isEmpty()) {
            m_sidecarError = trText(QStringLiteral("无法导出当前画布完整总谱（请打开总谱或手动选择基准总谱文件）"), QStringLiteral("Failed to export current master full score (open a full score or pick a reference file)"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        effectiveRefPath = tempRefXmlPath;
    }
    m_batchQueueResult.clear();
    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在批量处理 %1 份乐章（%2）…"), QStringLiteral("Batch processing %1 movements (%2)…")).arg(filePaths.size()).arg(cleanTask);
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> sidecarGuard(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!sidecarGuard) {
        if (!tempRefXmlPath.isEmpty()) QFile::remove(tempRefXmlPath);
        return;
    }
    if (!sidecarOk) {
        if (!tempRefXmlPath.isEmpty()) QFile::remove(tempRefXmlPath);
        m_sidecarBusy = false;
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    for (const QString& fp : validBatchFiles) {
        auto* f = new QFile(fp, multiPart);
        if (!f->open(QIODevice::ReadOnly)) {
            delete multiPart;
            if (!tempRefXmlPath.isEmpty()) QFile::remove(tempRefXmlPath);
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("无法读取批量输入文件：%1"), QStringLiteral("Cannot open batch file: %1")).arg(QFileInfo(fp).fileName());
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        QHttpPart part;
        part.setRawHeader("Content-Disposition", makeFileDisposition(QStringLiteral("files"), fp));
        part.setBodyDevice(f);
        multiPart->append(part);
    }
    auto addField = [multiPart](const QString& name, const QString& value) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(name));
        p.setBody(value.toUtf8());
        multiPart->append(p);
    };
    addField(QStringLiteral("task"), cleanTask);
    addField(QStringLiteral("preset"), preset.trimmed().isEmpty() ? QStringLiteral("b4") : preset.trimmed().toLower());
    addField(QStringLiteral("target_instrument"), targetInstrument.trimmed().toLower());
    addField(QStringLiteral("part_id"), partId.trimmed().isEmpty() ? QStringLiteral("id:P1") : partId.trimmed());
    addField(QStringLiteral("keyless_brass"), keylessBrass ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("preserve_keyless_brass"), preserveKeylessBrass ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("start_page_number"), QString::number(startPageNumber));

    QPointer<QFile> rfPtr;
    if (cleanTask == QStringLiteral("errata_batch")) {
        QFile* rf = !tempRefXmlPath.isEmpty()
            ? static_cast<QFile*>(new TempAutoDeleteFile(effectiveRefPath, multiPart))
            : new QFile(effectiveRefPath, multiPart);
        if (effectiveRefPath.isEmpty() || !rf->open(QIODevice::ReadOnly)) {
            delete multiPart;
            if (!tempRefXmlPath.isEmpty()) QFile::remove(tempRefXmlPath);
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("无法读取批量勘误基准总谱"), QStringLiteral("Cannot read reference full score for batch errata"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        rfPtr = QPointer<QFile>(rf);
        QHttpPart refPart;
        refPart.setRawHeader("Content-Disposition", makeFileDisposition(QStringLiteral("reference_score"), effectiveRefPath));
        refPart.setBodyDevice(rf);
        multiPart->append(refPart);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/batch-process")));
    req.setTransferTimeout(180000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, rfPtr]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (rfPtr) rfPtr->close();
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
        const int total = obj.value(QStringLiteral("total")).toInt(0);
        const int okCnt = obj.value(QStringLiteral("succeeded")).toInt(0);
        const int failCnt = obj.value(QStringLiteral("failed")).toInt(0);
        const QString zipUrl = obj.value(QStringLiteral("zip_url")).toString();
        const QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();

        QVariantMap resMap = obj.toVariantMap();
        if (zipUrl.startsWith(QStringLiteral("/api/jobs/")) && okCnt > 0) {
            QString cleanJid = jid.isEmpty() ? QUuid::createUuid().toString(QUuid::Id128).left(8) : jid;
            if (cleanJid.startsWith(QStringLiteral("batch_"), Qt::CaseInsensitive)) {
                cleanJid = cleanJid.mid(6);
            }
            const QString outZip = userExportsDir() + QStringLiteral("/batch_%1.zip").arg(cleanJid);
            QNetworkRequest zReq(QUrl(sidecarBaseUrl() + zipUrl));
            zReq.setTransferTimeout(60000);
            QNetworkReply* zRep = m_nam->get(zReq);
            connect(zRep, &QNetworkReply::finished, this, [this, zRep, resMap, outZip, total, okCnt, failCnt]() mutable {
                const QByteArray zBytes = zRep->readAll();
                const auto zErr = zRep->error();
                zRep->deleteLater();
                m_sidecarBusy = false;
                if (zErr == QNetworkReply::NoError && !zBytes.isEmpty() && writeAtomic(outZip, zBytes)) {
                    resMap[QStringLiteral("localZipPath")] = outZip;
                    m_batchQueueResult = resMap;
                    m_sidecarError.clear();
                    m_sidecarMessage = trText(QStringLiteral("整本批处理完成：成功 %1/%2（失败 %3），已打包至 %4"), QStringLiteral("Batch done: %1/%2 ok (%3 failed) -> %4")).arg(okCnt).arg(total).arg(failCnt).arg(QFileInfo(outZip).fileName());
                    setStatusBanner(m_sidecarMessage);
                    revealFileInExplorer(outZip);
                } else {
                    m_batchQueueResult = resMap;
                    m_sidecarError = trText(QStringLiteral("批处理已完成但下载打包 ZIP 失败"), QStringLiteral("Batch finished but ZIP download failed"));
                }
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
            });
            return;
        }
        m_sidecarBusy = false;
        m_batchQueueResult = resMap;
        m_sidecarMessage = trText(QStringLiteral("批处理完成：成功 %1/%2（失败 %3）"), QStringLiteral("Batch complete: %1/%2 ok (%3 failed)")).arg(okCnt).arg(total).arg(failCnt);
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
    });
}

void GracefulMelodyController::runMergeParts(const QStringList& filePaths, const QString& title, bool orchestralSort)
{
    if (m_sidecarBusy) return;
    m_lastMergeOutputPath.clear();
    if (filePaths.size() < 2) {
        m_sidecarError = trText(QStringLiteral("请至少选择 2 份分谱进行合并"), QStringLiteral("Select at least 2 parts to merge"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在按交响乐团标准声部顺序合并总谱…"), QStringLiteral("Merging parts into full score…"));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> sidecarGuard(this);
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!sidecarGuard) return;
    if (!sidecarOk) {
        m_sidecarBusy = false;
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    int openedCount = 0;
    for (const QString& p : filePaths) {
        auto* f = new QFile(p, multiPart);
        if (!f->open(QIODevice::ReadOnly)) {
            delete f;
            continue;
        }
        QHttpPart fp;
        fp.setRawHeader("Content-Disposition", makeFileDisposition(QStringLiteral("files"), p));
        fp.setBodyDevice(f);
        multiPart->append(fp);
        openedCount++;
    }
    if (openedCount != filePaths.size()) {
        delete multiPart;
        m_sidecarBusy = false;
        m_sidecarError = trText(QStringLiteral("部分分谱无法读取，已取消合谱"), QStringLiteral("Cannot read all parts. Merge cancelled."));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    auto addField = [multiPart](const QString& name, const QString& value) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(name));
        p.setBody(value.toUtf8());
        multiPart->append(p);
    };
    addField(QStringLiteral("title"), title.trimmed().isEmpty() ? QStringLiteral("Merged Full Score") : title.trimmed());
    addField(QStringLiteral("orchestral_sort"), orchestralSort ? QStringLiteral("true") : QStringLiteral("false"));
    addField(QStringLiteral("strip_cues"), QStringLiteral("true"));

    QNetworkReply* reply = m_nam->post(QNetworkRequest(QUrl(sidecarBaseUrl() + QStringLiteral("/api/merge"))), multiPart);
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
        const QString saveName = QStringLiteral("merged_%1.musicxml").arg(obj.value(QStringLiteral("job_id")).toString());
        m_sidecarMessage = trText(QStringLiteral("总谱合并完成，正在载入精修画布…"), QStringLiteral("Merge complete — opening in canvas…"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);

        downloadSidecarArtifactAndOpen(dlUrl, saveName, true);
    });
}


// =========================================================================
// v1.0.0 Berlin Philharmonic Multi-Movement Full-Set Part-Book Publisher
// =========================================================================

QString GracefulMelodyController::computePartbookAlignKey(const QStringList& filePaths, const QString& rosterPreset) const
{
    if (filePaths.isEmpty()) return QString();
    const QString cleanRoster = rosterPreset.trimmed().isEmpty() ? QStringLiteral("classical_12_10_8_8_6") : rosterPreset.trimmed().toLower();
    auto buildStatSig = [&filePaths, &cleanRoster]() -> QString {
        QString out;
        out.reserve(filePaths.size() * 96 + cleanRoster.size() + 16);
        out += QString::number(cleanRoster.size()) + QLatin1Char(':') + cleanRoster + QLatin1Char(';');
        for (const QString& fp : filePaths) {
            const QString c = fp.trimmed();
            const QFileInfo fi(c);
            if (c.isEmpty() || !fi.exists() || !fi.isFile() || !fi.isReadable() || fi.size() <= 0) {
                return QString();
            }
            const QString canon = fi.canonicalFilePath();
            const qint64 mtimeMs = fi.lastModified().toMSecsSinceEpoch();
            const qint64 ctimeMs = fi.metadataChangeTime().toMSecsSinceEpoch();
            out += QString::number(canon.size()) + QLatin1Char(':') + canon
                + QLatin1Char('|') + QString::number(fi.size())
                + QLatin1Char('|') + QString::number(mtimeMs)
                + QLatin1Char('|') + QString::number(ctimeMs) + QLatin1Char(';');
        }
        return out;
    };
    const QString preSig = buildStatSig();
    if (preSig.isEmpty()) return QString();

    static QMutex cacheMu;
    static QList<QPair<QString, QString>> lruCache;
    {
        QMutexLocker lock(&cacheMu);
        for (int i = 0; i < lruCache.size(); ++i) {
            if (lruCache[i].first == preSig) {
                const QString hit = lruCache[i].second;
                if (i != 0) lruCache.move(i, 0);
                return hit;
            }
        }
    }
    QList<QPair<QString, QByteArray>> snaps;
    QString key;
    QStringList bad;
    if (!loadMovementSnapshots(filePaths, cleanRoster, snaps, key, bad)) {
        return QString();
    }
    // Verify pre-read and post-read file metadata match before caching (prevents TOCTOU cache poisoning).
    const QString postSig = buildStatSig();
    if (!postSig.isEmpty() && postSig == preSig) {
        QMutexLocker lock(&cacheMu);
        for (int i = 0; i < lruCache.size(); ++i) {
            if (lruCache[i].first == postSig) {
                lruCache.removeAt(i);
                break;
            }
        }
        lruCache.prepend({ postSig, key });
        while (lruCache.size() > 8) {
            lruCache.removeLast();
        }
    }
    return key;
}

void GracefulMelodyController::runPartbookAlign(const QStringList& filePaths, const QString& rosterPreset)
{
    if (m_sidecarBusy) return;
    // B8-03: Always clear stale alignment plan upfront before validating inputs!
    m_partbookAlignPlan.clear();
    if (filePaths.isEmpty() || filePaths.size() > 12) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请选择 1 到 12 个乐章文件以预览席位对齐"), QStringLiteral("Select 1 to 12 movement files to preview stand alignment"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const QString cleanRoster = rosterPreset.trimmed().isEmpty() ? QStringLiteral("classical_12_10_8_8_6") : rosterPreset.trimmed().toLower();
    QList<QPair<QString, QByteArray>> snapshots;
    QString alignKey;
    QStringList missingFiles;
    if (!loadMovementSnapshots(filePaths, cleanRoster, snapshots, alignKey, missingFiles)) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("存在失效或不可读的乐章文件，无法预览席位对齐：%1"), QStringLiteral("Missing or unreadable movement file(s): %1")).arg(missingFiles.join(QStringLiteral(", ")));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = trText(QStringLiteral("正在分析 %1 个乐章的交响席位对齐与 TACET 分布…"), QStringLiteral("Analyzing stand alignment & TACET map across %1 movements…")).arg(snapshots.size());
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> self(this);
    if (!ensureSidecarRunning(&err)) {
        if (!self) return;
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!self) return;

    // R2-02: Upload the EXACT immutable QByteArray snapshots hashed into alignKey (zero TOCTOU!).
    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    for (const auto& item : snapshots) {
        QHttpPart p;
        p.setRawHeader("Content-Disposition", makeFileDisposition(QStringLiteral("files"), item.first));
        p.setBody(item.second);
        multiPart->append(p);
    }
    QHttpPart rp;
    rp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"roster_preset\""));
    rp.setBody(cleanRoster.toUtf8());
    multiPart->append(rp);

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/partbook-align")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, alignKey]() {
        const QByteArray raw = reply->readAll();
        const int httpStatus = reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        reply->deleteLater();
        m_sidecarBusy = false;
        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || httpStatus != 200 || !doc.isObject()) {
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject()
                ? doc.object().value(QStringLiteral("detail")).toString(errText.isEmpty() ? QStringLiteral("HTTP %1").arg(httpStatus) : errText)
                : (errText.isEmpty() ? QStringLiteral("HTTP %1").arg(httpStatus) : errText);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        QVariantMap planMap = obj.toVariantMap();
        planMap.insert(QStringLiteral("align_key"), alignKey);
        m_partbookAlignPlan = planMap;
        const int standsCnt = obj.value(QStringLiteral("stand_count")).toInt(0);
        const int mvCnt = obj.value(QStringLiteral("movement_count")).toInt(0);
        int tacetCnt = obj.value(QStringLiteral("total_tacet_entries")).toInt(-1);
        if (tacetCnt < 0) {
            tacetCnt = 0;
            for (const QJsonValue& sv : obj.value(QStringLiteral("stands")).toArray()) {
                tacetCnt += sv.toObject().value(QStringLiteral("tacet_movements")).toArray().size();
            }
        }
        m_sidecarMessage = trText(QStringLiteral("席位对齐预览完成：%1 个乐章 · %2 个乐团席位 · %3 处自动 TACET（可勾选单个席位精准重印）"), QStringLiteral("Alignment ready: %1 movements · %2 stands · %3 TACET entries (pick stands for single-stand reprint)")).arg(mvCnt).arg(standsCnt).arg(tacetCnt);
        setStatusBanner(m_sidecarMessage);
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
    });
}

void GracefulMelodyController::runStripOmrUncertainOnCurrent(bool inPlace)
{
    runStripOmrUncertainImpl(inPlace, -1);
}

void GracefulMelodyController::runStripSingleOmrUncertainOnCurrent(int checkIndex, bool inPlace)
{
    if (checkIndex < 0 || checkIndex >= m_scanChecks.size()) return;
    const QVariantMap targetMap = m_scanChecks[checkIndex].toMap();
    if (targetMap.value(QStringLiteral("kind")).toString().trimmed().toLower() != QStringLiteral("uncertain")) {
        return;
    }
    runStripOmrUncertainImpl(inPlace, checkIndex);
}

void GracefulMelodyController::runStripOmrUncertainImpl(bool inPlace, int singleCheckIndex)
{
    if (m_sidecarBusy) return;
    if (!m_hasScore) {
        m_sidecarError = trText(QStringLiteral("当前画布没有打开的乐谱"), QStringLiteral("No open score in canvas"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    const bool isSingle = (singleCheckIndex >= 0);
    QVariantMap targetCheckMap;
    int resolvedPartIndex = -1;
    int resolvedBarPos = -1;
    if (isSingle) {
        if (singleCheckIndex >= m_scanChecks.size()) return;
        targetCheckMap = m_scanChecks[singleCheckIndex].toMap();
        if (targetCheckMap.value(QStringLiteral("kind")).toString().trimmed().toLower() != QStringLiteral("uncertain")) {
            return;
        }
        // B12-01: Reject explicit blank/whitespace/null marker locally BEFORE exporting XML or calling sidecar!
        if (targetCheckMap.contains(QStringLiteral("marker"))) {
            const QVariant mv = targetCheckMap.value(QStringLiteral("marker"));
            if (mv.isNull() || mv.typeId() != QMetaType::QString || mv.toString().trimmed().isEmpty()) {
                m_sidecarError = trText(QStringLiteral("单针目标包含无效或空白的 marker 字段，已中止删除"), QStringLiteral("Single-pin target has an explicit blank or null marker; aborted"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
        }
        // B12-R4-02: Resolve bar strictly via shared resolveScanCheckBar (rejects bar vs bar_position conflicts!)
        resolvedBarPos = resolveScanCheckBar(targetCheckMap);
        if (resolvedBarPos < 1) {
            m_sidecarError = trText(QStringLiteral("单针目标的小节号存在冲突或无效，已中止删除"), QStringLiteral("Single-pin target has conflicting or invalid bar / bar_position; aborted"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        // B12-07: Resolve authoritative part_index against the live MasterScore p->partName()
        // BEFORE exporting MusicXML (never send stale pre-reimport part_id or conflicting part_name!).
        bool partIdxOk = false;
        const int parsedPartIdx = targetCheckMap.contains(QStringLiteral("part_index"))
            ? targetCheckMap.value(QStringLiteral("part_index")).toInt(&partIdxOk)
            : -1;
        const int origPartIdx = partIdxOk ? parsedPartIdx : -1;
        const QString origPartName = targetCheckMap.value(QStringLiteral("part_name")).toString().trimmed();
        Score* liveScore = nullptr;
        if (auto master = globalContext() ? globalContext()->currentMasterNotation() : nullptr) {
            if (master->notation() && master->notation()->elements()) {
                liveScore = master->notation()->elements()->msScore();
            }
        }
        if (liveScore && !liveScore->parts().empty()) {
            // B12-07: Shared part resolver (exact parity with locateScanCheck) — fail closed on any ambiguity!
            resolvedPartIndex = resolveLiveScorePartIndex(liveScore, origPartIdx, origPartName);
            if (resolvedPartIndex < 0) {
                m_sidecarError = trText(QStringLiteral("当前乐谱声部已变更或无法唯一定位，已中止删除"), QStringLiteral("Score part identity changed or could not be uniquely resolved; aborted single-pin confirmation"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
        } else {
            m_sidecarError = trText(QStringLiteral("无法读取当前总谱声部列表，已中止单针确认"), QStringLiteral("Unable to inspect live score parts; aborted single-pin confirmation"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
    }
    const bool effInPlace = inPlace && !m_preferSaveAsCopy;
    const int revision = m_scoreRevision;
    const QString xmlPath = exportMasterScoreTempXml();
    if (xmlPath.isEmpty()) {
        m_sidecarError = trText(QStringLiteral("无法导出当前乐谱快照"), QStringLiteral("Failed to export current score"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_sidecarMessage = isSingle
        ? (trText(QStringLiteral("正在确认并清除该处 OMR 存疑锚点…"), QStringLiteral("Confirming & stripping selected OMR uncertain pin…")))
        : (trText(QStringLiteral("正在清除已复核的 OMR 存疑标记…"), QStringLiteral("Stripping reviewed OMR uncertain markers…")));
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    QPointer<GracefulMelodyController> self(this);
    if (!ensureSidecarRunning(&err)) {
        QFile::remove(xmlPath);
        if (!self) return;
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!self) { QFile::remove(xmlPath); return; }

    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    auto* f = new TempAutoDeleteFile(xmlPath, multiPart);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multiPart;
        QFile::remove(xmlPath);
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = QStringLiteral("Cannot open temporary MusicXML");
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    QHttpPart fp;
    fp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"file\"; filename=\"live.musicxml\""));
    fp.setBodyDevice(f);
    multiPart->append(fp);
    if (isSingle) {
        QVariantMap payloadMap;
        // B12-07 & B12-R4-02: Part identity & bar index were already uniquely resolved via shared resolvers!
        payloadMap.insert(QStringLiteral("part_index"), resolvedPartIndex);
        payloadMap.insert(QStringLiteral("bar_position"), resolvedBarPos);
        if (targetCheckMap.contains(QStringLiteral("voice"))) {
            payloadMap.insert(QStringLiteral("voice"), targetCheckMap.value(QStringLiteral("voice")).toString());
        }
        if (targetCheckMap.contains(QStringLiteral("detail"))) {
            payloadMap.insert(QStringLiteral("detail"), targetCheckMap.value(QStringLiteral("detail")).toString());
        }
        if (targetCheckMap.contains(QStringLiteral("marker"))) {
            payloadMap.insert(QStringLiteral("marker"), targetCheckMap.value(QStringLiteral("marker")).toString().trimmed());
        }
        if (targetCheckMap.contains(QStringLiteral("pin")) && !targetCheckMap.value(QStringLiteral("pin")).toMap().isEmpty()) {
            payloadMap.insert(QStringLiteral("pin"), targetCheckMap.value(QStringLiteral("pin")).toMap());
        } else {
            payloadMap.insert(QStringLiteral("pin"), QVariant());
        }
        QHttpPart tp;
        tp.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"target_json\""));
        tp.setBody(QJsonDocument(QJsonObject::fromVariantMap(payloadMap)).toJson(QJsonDocument::Compact));
        multiPart->append(tp);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/strip-omr-uncertain")));
    req.setTransferTimeout(60000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, f = QPointer<QFile>(f), revision, effInPlace, isSingle, targetCheckMap]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        if (f) f->close();
        reply->deleteLater();

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        // B8-04: Always check revision across BOTH in-place and Save-as-Copy modes!
        if (m_scoreRevision != revision) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("清除存疑期间乐谱已更改，请重试"), QStringLiteral("Score changed while stripping markers. Retry."));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const QJsonValue removedVal = meta.value(QStringLiteral("removed_uncertain_markers"));
        const QJsonValue remainingVal = meta.value(QStringLiteral("remaining_uncertain_markers"));
        auto parseExactInt = [](const QJsonValue& v, int& out) -> bool {
            if (!v.isDouble()) return false;
            const double d = v.toDouble(std::numeric_limits<double>::quiet_NaN());
            if (!std::isfinite(d) || std::floor(d) != d || d < -1e9 || d > 1e9) return false;
            out = static_cast<int>(d);
            return true;
        };
        int removedXml = -1;
        int remainingXml = -1;
        const bool hasValidCounts = parseExactInt(removedVal, removedXml) && parseExactInt(remainingVal, remainingXml);
        // B12-04: Validate targeted flag & count bounds so legacy/untargeted endpoints can NEVER silently clear all markers!
        if (isSingle) {
            const bool targeted = meta.value(QStringLiteral("targeted")).toBool(false);
            if (!targeted || !hasValidCounts || removedXml < 0 || removedXml > 1 || remainingXml < 0) {
                m_sidecarBusy = false;
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("单针确认响应异常（服务端未确认单点目标或删除数越界），已中止修改"), QStringLiteral("Invalid single-pin confirmation response (untargeted or out-of-range count); aborted"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
        } else if (!hasValidCounts || removedXml < 0 || remainingXml < 0) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("批量清除响应缺少有效统计字段，已中止修改"), QStringLiteral("Batch clear response missing valid counts; aborted"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        // B12-05: If XML still has uncertain markers and 0 were removed, target missed — NEVER drop checks or emit an unchanged copy!
        if (removedXml == 0) {
            if (remainingXml > 0) {
                m_sidecarBusy = false;
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("当前乐谱 XML 中未匹配到该存疑标记（仍有 %1 条未确认标记），已保留检查项"), QStringLiteral("Target uncertain marker not matched in score XML (%1 marker(s) still remain); check retained")).arg(remainingXml);
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (!effInPlace) {
                m_sidecarBusy = false;
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("当前乐谱 XML 中无残留存疑标记，未生成空白副本；请关闭「另存为新演出稿」以清除会话提示"), QStringLiteral("No XML uncertain markers remain to strip into a copy; disable Save-as-Copy to clear session check"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            QVariantList remainingChecks;
            QList<QPair<int, QVariant>> removedSession;
            bool removedOne = false;
            for (int idx = 0; idx < m_scanChecks.size(); ++idx) {
                const QVariant& v = m_scanChecks[idx];
                const QVariantMap vm = v.toMap();
                if (isSingle) {
                    if (!removedOne && sameScanCheckItem(vm, targetCheckMap)) {
                        removedOne = true;
                        removedSession.append({ idx, v });
                        continue;
                    }
                    remainingChecks.append(v);
                } else {
                    if (vm.value(QStringLiteral("kind")).toString() == QStringLiteral("uncertain")) {
                        removedSession.append({ idx, v });
                    } else {
                        remainingChecks.append(v);
                    }
                }
            }
            const int clearedSession = static_cast<int>(removedSession.size());
            if (clearedSession > 0) {
                const QString undoLbl = isSingle
                    ? (trText(QStringLiteral("确认单个 OMR 存疑锚点"), QStringLiteral("Confirm Single OMR Pin")))
                    : (trText(QStringLiteral("清除 OMR 存疑标记"), QStringLiteral("Clear OMR Uncertain Markers")));
                INotationPtr curNot = globalContext() ? globalContext()->currentNotation() : nullptr;
                const int curNativeIdx = (curNot && curNot->undoStack())
                    ? static_cast<int>(curNot->undoStack()->currentStateIndex())
                    : -1;
                InPlaceUndoSnapshot sessionSnap;
                if (buildSessionChecksSnapshot(sessionSnap, undoLbl,
                                               m_currentMeasurePos, m_currentStaffIndex,
                                               removedSession, sharedScanSessionToken(), curNativeIdx, this)) {
                    // B12-08 & B12-R6-05: Truncate abandoned native redo branch via notifying INotationUndoStack API
                    // so UndoHistoryModel immediately drops stale redo rows, and prune stale session snapshots > curNativeIdx!
                    if (curNot && curNot->undoStack()) {
                        QScopedValueRollback<bool> guard(sharedInNativeUndoRedo(), true);
                        curNot->undoStack()->truncateRedoStack();
                    }
                    auto& uStack = sharedInPlaceUndo();
                    for (int i = uStack.size() - 1; i >= 0; --i) {
                        if (uStack[i].compressedXml.isEmpty() && uStack[i].hasScanChecks && uStack[i].nativeStateIdx > curNativeIdx) {
                            uStack.removeAt(i);
                        }
                    }
                    if (curNativeIdx >= 0) {
                        sharedLastNativeIdx() = curNativeIdx;
                    }
                    appendInPlaceSnapshot(sharedInPlaceUndo(), std::move(sessionSnap));
                    sharedInPlaceRedo().clear();
                }
            }
            m_scanChecks = remainingChecks;
            m_readinessReport.clear();
            updateActiveScanHighlight(false);
            m_sidecarBusy = false;
            m_sidecarMessage = trText(QStringLiteral("已确认并清除 %1 条会话存疑提示（乐谱 XML 中已确认无残留标记）"), QStringLiteral("Cleared %1 session uncertain check(s) (confirmed 0 XML markers remaining)")).arg(clearedSession);
            for (auto* peer : activeInstances()) {
                if (peer && peer->m_inited) peer->refreshUndoState();
            }
            setStatusBanner(m_sidecarMessage);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        // In Save-as-Copy mode (!effInPlace), NEVER mutate original score's m_scanChecks; persist filtered
        // remaining checks & compare pages into reviewed_score_<jid>/review.json for the new copy window (R2-04/beta12)!
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        QString jid = obj.value(QStringLiteral("job_id")).toString().trimmed();
        jid.replace(QRegularExpression(QStringLiteral("[^A-Za-z0-9_-]")), QStringLiteral("_"));
        if (jid.isEmpty()) jid = QUuid::createUuid().toString(QUuid::Id128).left(8);
        const QString copyStem = QStringLiteral("reviewed_score_%1").arg(jid);
        if (effInPlace) {
            if (isSingle) {
                m_pendingClearSingleUncertainCheck = targetCheckMap;
            } else {
                m_pendingClearUncertainChecks = true;
            }
        } else {
            QVariantList keptChecks;
            bool removedOne = false;
            for (const QVariant& cv : m_scanChecks) {
                const QVariantMap cm = cv.toMap();
                if (isSingle) {
                    if (!removedOne && sameScanCheckItem(cm, targetCheckMap)) {
                        removedOne = true;
                        continue;
                    }
                    keptChecks.append(cv);
                } else {
                    if (cm.value(QStringLiteral("kind")).toString() != QStringLiteral("uncertain")) {
                        keptChecks.append(cv);
                    }
                }
            }
            if (!keptChecks.isEmpty() || !m_omrComparePages.isEmpty()) {
                QVariantMap copyReview;
                copyReview.insert(QStringLiteral("score"), copyStem + QStringLiteral(".musicxml"));
                copyReview.insert(QStringLiteral("checks"), keptChecks);
                copyReview.insert(QStringLiteral("pages"), m_omrComparePages);
                copyReview.insert(QStringLiteral("measureConfidence"), m_omrMeasureConfidence);
                copyReview.insert(QStringLiteral("measureBboxes"), m_omrMeasureBboxes);
                copyReview.insert(QStringLiteral("overallConfidence"), m_omrOverallConfidence);
                copyReview.insert(QStringLiteral("pageStarts"), m_omrPageStarts);
                copyReview.insert(QStringLiteral("bars"), m_omrOriginalMeasureCount);
                copyReview.insert(QStringLiteral("summary"), m_lastOmrSummary);
                m_pendingCopyReviewJobId = copyStem;
                m_pendingCopyReviewManifest = copyReview;
            }
        }
        m_sidecarMessage = trText(
            QStringLiteral("已清除 %1 处 OMR 存疑标记，正在%2…"),
            QStringLiteral("Removed %1 OMR uncertain marker(s) — %2…"))
            .arg(removedXml)
            .arg(effInPlace
                     ? trText(QStringLiteral("更新画布"), QStringLiteral("updating canvas"))
                     : trText(QStringLiteral("另存为复核副本"), QStringLiteral("opening reviewed copy")));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        downloadSidecarArtifactAndOpen(dlUrl, copyStem + QStringLiteral(".musicxml"), true, revision, effInPlace,
                                       isSingle
                                           ? (trText(QStringLiteral("确认单个 OMR 存疑锚点"), QStringLiteral("Confirm Single OMR Pin")))
                                           : (trText(QStringLiteral("清除 OMR 存疑标记"), QStringLiteral("Clear OMR Uncertain Markers"))));
    });
}

void GracefulMelodyController::runPublishPartBooks(
    const QStringList& filePaths,
    const QString& paperPreset,
    const QString& rosterPreset,
    const QString& workTitle,
    const QString& composer,
    const QString& orchestraName,
    const QString& archiveCode,
    bool addCueNotes,
    bool imposeBooklets,
    bool engravePdf,
    bool continuousRehearsals,
    const QStringList& filterSeatKeys)
{
    if (m_sidecarBusy) return;
    QStringList validFiles;
    QStringList missingFiles;
    for (const QString& fp : filePaths) {
        const QString c = fp.trimmed();
        const QFileInfo fi(c);
        if (c.isEmpty() || !fi.exists() || !fi.isFile() || !fi.isReadable() || fi.size() <= 0) {
            missingFiles.append(c.isEmpty() ? QStringLiteral("(empty)") : fi.fileName());
        } else {
            validFiles.append(c);
        }
    }
    if (!missingFiles.isEmpty()) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("存在失效或找不到的乐章文件，已中止出版：%1"), QStringLiteral("Missing movement file(s) — publishing aborted: %1")).arg(missingFiles.join(QStringLiteral(", ")));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (validFiles.isEmpty() || validFiles.size() > 12) {
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("请选择 1 到 12 个乐章 MusicXML / MXL 文件"), QStringLiteral("Select 1 to 12 movement MusicXML / MXL files"));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    const QString presetClean = paperPreset.trimmed().isEmpty() ? QStringLiteral("b4") : paperPreset.trimmed().toLower();
    const QString rosterClean = rosterPreset.trimmed().isEmpty() ? QStringLiteral("classical_12_10_8_8_6") : rosterPreset.trimmed().toLower();
    QStringList cleanSeatKeys;
    for (const QString& sk : filterSeatKeys) {
        const QString c = sk.trimmed();
        if (!c.isEmpty() && !cleanSeatKeys.contains(c)) cleanSeatKeys.append(c);
    }
    // B8-02: Verify live byte-exact content fingerprint (bypassing QML memo cache) before surgical stand reprint!
    if (!cleanSeatKeys.isEmpty()) {
        const QString expectedKey = m_partbookAlignPlan.value(QStringLiteral("align_key")).toString();
        QList<QPair<QString, QByteArray>> checkSnaps;
        QString liveKey;
        QStringList checkBad;
        const bool snapOk = loadMovementSnapshots(validFiles, rosterClean, checkSnaps, liveKey, checkBad);
        if (expectedKey.isEmpty() || !snapOk || liveKey.isEmpty() || expectedKey != liveKey) {
            m_partbookAlignPlan.clear();
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("乐章文件内容或编制已变更，请重新点击「预览席位/TACET」后再精准重印"), QStringLiteral("Movement files or roster changed since preview — click Preview Stands again before reprinting"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
    }
    QString baseName = workTitle.trimmed().isEmpty() ? QFileInfo(validFiles.first()).completeBaseName() : workTitle.trimmed();
    baseName.replace(QRegularExpression(QStringLiteral("[\\\\/:*?\"<>|]")), QStringLiteral("_"));
    if (baseName.isEmpty()) baseName = QStringLiteral("symphony");

    QString savePath;
    QPointer<GracefulMelodyController> self(this);
    if (qEnvironmentVariableIsSet("GRACEFUL_MELODY_SELFTEST_DIR")) {
        savePath = userExportsDir() + QStringLiteral("/selftest_partbooks.zip");
    } else {
        savePath = pickSaveFile(
            trText(QStringLiteral("出版多乐章成套分谱册 (ZIP)"), QStringLiteral("Publish Multi-Movement Part-Books (ZIP)")),
            QStringLiteral("%1_partbooks.zip").arg(baseName),
            QStringLiteral("ZIP Archive (*.zip)"));
    }
    if (!self || savePath.isEmpty()) return;
    if (m_sidecarBusy) return;
    if (!savePath.endsWith(QStringLiteral(".zip"), Qt::CaseInsensitive)) {
        savePath += QStringLiteral(".zip");
    }

    m_statusBanner.clear();
    emit statusBannerChanged();
    m_sidecarBusy = true;
    m_sidecarError.clear();
    m_partbookReport.clear();
    m_sidecarMessage = trText(QStringLiteral("正在按交响乐团席位对齐 %1 个乐章并出版成套分谱册（封面 + TACET + 骑马钉册 + 谱务印单）…"), QStringLiteral("Publishing %1-movement full-set part-books (covers, TACET, duplex booklets & print order)…")).arg(validFiles.size());
    emit sidecarStateChanged();
    broadcastStateToAllInstances(this);

    QString err;
    const bool sidecarOk = ensureSidecarRunning(&err);
    if (!self) return;
    if (!sidecarOk) {
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = err;
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }

    // R2-02: Capture ONE immutable QByteArray snapshot per movement and verify its fingerprint matches
    // the previewed alignment plan on the EXACT bytes uploaded (eliminating TOCTOU across pickSaveFile!).
    QList<QPair<QString, QByteArray>> uploadSnapshots;
    QString snapKey;
    QStringList snapBadFiles;
    if (!loadMovementSnapshots(validFiles, rosterClean, uploadSnapshots, snapKey, snapBadFiles)) {
        m_sidecarBusy = false;
        m_sidecarMessage.clear();
        m_sidecarError = trText(QStringLiteral("无法读取乐章文件：%1"), QStringLiteral("Cannot read movement file(s): %1")).arg(snapBadFiles.join(QStringLiteral(", ")));
        emit sidecarStateChanged();
        broadcastStateToAllInstances(this);
        return;
    }
    if (!cleanSeatKeys.isEmpty()) {
        const QString expectedKey = m_partbookAlignPlan.value(QStringLiteral("align_key")).toString();
        if (expectedKey.isEmpty() || snapKey.isEmpty() || expectedKey != snapKey) {
            m_partbookAlignPlan.clear();
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("保存期间乐章文件内容已变化，已中止精准重印，请重新预览席位"), QStringLiteral("Movement files changed before upload — reprint aborted; click Preview Stands again"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
    }

    auto* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    for (const auto& item : uploadSnapshots) {
        QHttpPart p;
        p.setRawHeader("Content-Disposition", makeFileDisposition(QStringLiteral("files"), item.first));
        p.setBody(item.second);
        multiPart->append(p);
    }

    QList<QPair<QString, QString>> formFields{
             { QStringLiteral("preset"), presetClean },
             { QStringLiteral("roster_preset"), rosterClean },
             { QStringLiteral("work_title"), workTitle.trimmed() },
             { QStringLiteral("composer"), composer.trimmed() },
             { QStringLiteral("orchestra_name"), orchestraName.trimmed() },
             { QStringLiteral("archive_code"), archiveCode.trimmed() },
             { QStringLiteral("add_cue_notes"), addCueNotes ? QStringLiteral("true") : QStringLiteral("false") },
             { QStringLiteral("impose_booklets"), imposeBooklets ? QStringLiteral("true") : QStringLiteral("false") },
             { QStringLiteral("engrave_pdf"), engravePdf ? QStringLiteral("true") : QStringLiteral("false") },
             { QStringLiteral("continuous_rehearsals"), continuousRehearsals ? QStringLiteral("true") : QStringLiteral("false") },
         };
    if (!cleanSeatKeys.isEmpty()) {
        formFields.append({ QStringLiteral("part_filter_seat_keys"),
                            QString::fromUtf8(QJsonDocument(QJsonArray::fromStringList(cleanSeatKeys)).toJson(QJsonDocument::Compact)) });
    }
    for (const auto& kv : formFields) {
        QHttpPart p;
        p.setHeader(QNetworkRequest::ContentDispositionHeader, QStringLiteral("form-data; name=\"%1\"").arg(kv.first));
        p.setBody(kv.second.toUtf8());
        multiPart->append(p);
    }

    QNetworkRequest req(QUrl(sidecarBaseUrl() + QStringLiteral("/api/score/partbook-publish-zip")));
    req.setTransferTimeout(engravePdf ? 600000 : 180000);
    QNetworkReply* reply = m_nam->post(req, multiPart);
    multiPart->setParent(reply);
    connect(reply, &QNetworkReply::finished, this, [this, reply, savePath]() {
        const QByteArray raw = reply->readAll();
        const auto netErr = reply->error();
        const QString errText = reply->errorString();
        reply->deleteLater();

        const QJsonDocument doc = QJsonDocument::fromJson(raw);
        if (netErr != QNetworkReply::NoError || !doc.isObject()) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = doc.isObject() ? doc.object().value(QStringLiteral("detail")).toString(errText) : errText;
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }
        const QJsonObject obj = doc.object();
        const QJsonObject meta = obj.value(QStringLiteral("meta")).toObject();
        const QString dlUrl = obj.value(QStringLiteral("download_url")).toString();
        if (!dlUrl.startsWith(QStringLiteral("/api/jobs/"))) {
            m_sidecarBusy = false;
            m_sidecarMessage.clear();
            m_sidecarError = trText(QStringLiteral("未返回有效的分谱册 ZIP 下载链接"), QStringLiteral("Missing part-book publisher ZIP URL"));
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
            return;
        }

        QNetworkRequest dlReq(QUrl(sidecarBaseUrl() + dlUrl));
        dlReq.setTransferTimeout(120000);
        QNetworkReply* dl = m_nam->get(dlReq);
        connect(dl, &QNetworkReply::finished, this, [this, dl, savePath, meta]() {
            const int httpStatus = dl->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
            const QByteArray zipBytes = dl->readAll();
            const auto dlErr = dl->error();
            const QString dlErrStr = dl->errorString();
            dl->deleteLater();
            m_sidecarBusy = false;
            if (dlErr != QNetworkReply::NoError || httpStatus != 200 || !zipBytes.startsWith(QByteArray("\x50\x4b\x03\x04", 4))) {
                m_sidecarMessage.clear();
                m_sidecarError = (dlErr != QNetworkReply::NoError && !dlErrStr.isEmpty())
                    ? dlErrStr
                    : QStringLiteral("Part-book publisher ZIP download failed");
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            QSaveFile out(savePath);
            if (!out.open(QIODevice::WriteOnly) || out.write(zipBytes) != zipBytes.size() || !out.commit()) {
                m_sidecarMessage.clear();
                m_sidecarError = trText(QStringLiteral("无法写入分谱册 ZIP 文件"), QStringLiteral("Failed to write part-book publisher ZIP"));
                emit sidecarStateChanged();
                broadcastStateToAllInstances(this);
                return;
            }
            if (!meta.isEmpty()) {
                QVariantMap repMap = meta.toVariantMap();
                repMap[QStringLiteral("localZipPath")] = savePath;
                m_partbookReport = repMap;
            }
            const QString msg = trText(QStringLiteral("多乐章成套分谱册已出版：%1"), QStringLiteral("Published multi-movement part-books: %1")).arg(QFileInfo(savePath).fileName());
            m_sidecarMessage = msg;
            setStatusBanner(msg);
            emit sidecarStateChanged();
            broadcastStateToAllInstances(this);
        });
    });
}

