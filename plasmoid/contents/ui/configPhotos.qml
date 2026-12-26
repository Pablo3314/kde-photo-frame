// Configuración de fotos del Marco de Fotos: modo web (toda la biblioteca),
// álbumes compartidos y Google Photos Picker.
import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kcmutils as KCM
import "configApi.js" as Api

KCM.SimpleKCM {
    id: page

    readonly property string backendUrl: Api.normalizeUrl(
        (typeof plasmoid !== "undefined" && plasmoid.configuration)
            ? plasmoid.configuration.backendUrl : "")
    readonly property int contentMaxWidth: Kirigami.Units.gridUnit * 46
    readonly property color subtleColor: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.14)
    readonly property color cardColor: Kirigami.Theme.alternateBackgroundColor

    // ------------------------------------------------------------ estado
    property bool loadedConfig: false
    property bool loadedState: false
    property bool connectionFailed: false
    property string connectionError: ""

    property var state: ({})
    property var cfg: ({})
    property var web: ({})
    property var picker: ({})
    property var job: ({ state: "idle" })

    readonly property var albums: (page.state && page.state.albums) ? page.state.albums : []
    readonly property var syncInfo: (page.state && page.state.sync) ? page.state.sync : ({})
    readonly property bool syncing: (page.syncInfo.running === true) || (page.web.syncing === true)
    readonly property bool jobActive: Api.jobActive(page.job.state || "idle")
    readonly property bool webConnected: page.web.connected === true
    readonly property bool webLoginOpen: page.web.login_window_open === true
    readonly property bool webSyncing: page.web.syncing === true
    readonly property bool pickerHasClient: page.picker.has_client === true
    readonly property bool pickerConnected: page.picker.connected === true
    readonly property int pickerImported: Number(page.picker.imported || 0)
    property bool pickerHasSecret: false

    // --------------------------------------------------------- formularios
    property bool addingAlbum: false
    property string albumMessage: ""
    property bool albumMessageOk: false
    property var pendingAlbum: null

    property bool savingPickerCreds: false
    property string pickerCredsMessage: ""
    property bool pickerCredsOk: false

    property bool pickerBusy: false
    property string pickerMessage: ""
    property bool pickerMessageOk: false

    property bool webBusy: false
    property string webMessage: ""
    property bool webMessageOk: false

    property bool syncBusy: false
    property string syncMessage: ""
    property bool syncMessageOk: false

    // ------------------------------------------------------------- textos
    readonly property string webStatusText: {
        var w = page.web || {};
        if (!w.connected) return i18n("Sin sesión iniciada");
        var who = w.account ? w.account : i18n("tu cuenta de Google");
        var n = Number(w.photo_count || 0);
        return i18n("Conectado como %1 · %2 · última sincronización: %3",
                    who, i18np("%1 foto", "%1 fotos", n), Api.formatWhen(w.last_sync));
    }
    readonly property string webProgressText: {
        var p = (page.web && page.web.progress) ? page.web.progress : {};
        var found = Number(p.found || 0);
        var pages = Number(p.pages || 0);
        if (pages <= 0) return i18n("Leyendo la biblioteca de Google Fotos…");
        return i18n("Leyendo la biblioteca… %1 encontradas (%2 páginas).",
                    i18np("%1 foto", "%1 fotos", found), pages);
    }
    readonly property string webWarningText: {
        var w = page.web || {};
        var parts = [];
        if (w.last_error) parts.push(String(w.last_error));
        if (w.warning) parts.push(String(w.warning));
        return parts.join(" ");
    }
    readonly property string webActionLabel: {
        if (page.webBusy) return i18n("Un momento…");
        return page.webConnected ? i18n("Volver a iniciar sesión…") : i18n("Iniciar sesión…");
    }
    readonly property string jobTitle: {
        var map = {
            "starting": i18n("Iniciando conexión con Google Fotos…"),
            "awaiting_oauth": i18n("Esperando autorización de Google"),
            "authorizing": i18n("Autorizando…"),
            "creating": i18n("Creando la selección de fotos…"),
            "awaiting_pick": i18n("Elige las fotos en Google Fotos"),
            "importing": i18n("Importando fotos al marco…"),
            "done": i18n("Importación completada"),
            "error": i18n("No se pudo completar la importación")
        };
        return map[page.job.state] || "";
    }
    readonly property string pickerLinkUrl: {
        if (page.job.state === "awaiting_oauth" && page.job.auth_url) return String(page.job.auth_url);
        if (page.job.state === "awaiting_pick" && page.job.picker_url) return String(page.job.picker_url);
        return "";
    }
    readonly property string pickerLinkLabel: {
        if (page.job.state === "awaiting_oauth") return i18n("Abrir la autorización de Google en el navegador");
        return i18n("Abrir el selector de Google Fotos en el navegador");
    }
    readonly property string pickerJobProgress: {
        if (page.job.state === "importing" && Number(page.job.total) > 0) {
            return i18n("%1 de %2 importadas", Number(page.job.imported || 0), Number(page.job.total || 0));
        }
        if (page.job.state === "done") {
            var text = i18n("%1 importadas", Number(page.job.imported || 0));
            if (Number(page.job.skipped || 0) > 0) text += i18n(" · %1 omitidas", Number(page.job.skipped));
            if (Number(page.job.failures || 0) > 0) text += i18n(" · %1 con error", Number(page.job.failures));
            return text;
        }
        return "";
    }
    readonly property string pickerStatusText: {
        if (page.pickerConnected) return i18n("Conectado: tu cuenta de Google está autorizada.");
        if (page.pickerHasClient) return i18n("Credenciales guardadas; la cuenta se autoriza al elegir fotos.");
        return i18n("Sin configurar: faltan el ID de cliente y el secreto de OAuth.");
    }
    readonly property string syncErrorsText: {
        var errors = (page.syncInfo && page.syncInfo.errors) ? page.syncInfo.errors : {};
        var parts = [];
        for (var key in errors) {
            if (Object.prototype.hasOwnProperty.call(errors, key)) parts.push(String(errors[key]));
        }
        return parts.join("\n");
    }

    // ------------------------------------------------------------- acciones
    function applyState(data) {
        page.state = data;
        page.web = data.web || {};
        page.picker = data.picker || {};
        if (data.picker && data.picker.job) page.job = data.picker.job;
        page.loadedState = true;
        page.connectionFailed = false;
        page.connectionError = "";
    }

    function loadState() {
        Api.get(page.backendUrl, "/api/state", function(ok, status, data, detail) {
            if (ok && data) {
                page.applyState(data);
            } else if (!page.loadedState) {
                page.connectionFailed = true;
                page.connectionError = detail || i18n("No se pudo conectar con el servicio local.");
            }
        });
    }

    function loadConfig() {
        Api.get(page.backendUrl, "/api/config", function(ok, status, data, detail) {
            if (ok && data) {
                page.cfg = data;
                page.loadedConfig = true;
                var p = data.picker || {};
                page.pickerHasSecret = !!p.has_client_secret;
                if (pickerIdField.text === "") pickerIdField.text = p.client_id || "";
            } else if (!page.loadedConfig) {
                page.connectionFailed = true;
                page.connectionError = detail || i18n("No se pudo conectar con el servicio local.");
            }
        });
    }

    function reloadAll() {
        page.loadConfig();
        page.loadState();
    }

    function setWebMessage(text, ok) {
        page.webMessage = text || "";
        page.webMessageOk = ok === true;
    }
    function setAlbumMessage(text, ok) {
        page.albumMessage = text || "";
        page.albumMessageOk = ok === true;
    }
    function setPickerCredsMessage(text, ok) {
        page.pickerCredsMessage = text || "";
        page.pickerCredsOk = ok === true;
    }
    function setPickerMessage(text, ok) {
        page.pickerMessage = text || "";
        page.pickerMessageOk = ok === true;
    }
    function setSyncMessage(text, ok) {
        page.syncMessage = text || "";
        page.syncMessageOk = ok === true;
    }

    // --- modo web
    function webLogin() {
        if (page.webBusy) return;
        page.webBusy = true;
        page.setWebMessage("", true);
        Api.post(page.backendUrl, "/api/web/login", {}, function(ok, status, data, detail) {
            page.webBusy = false;
            if (ok && data) {
                if (data.already_open) {
                    page.setWebMessage(i18n("La ventana de inicio de sesión ya está abierta. Termina de iniciar sesión en ella."), true);
                } else {
                    page.setWebMessage(i18n("Se abrió la ventana de inicio de sesión. Cuando veas tus fotos en Google Fotos, pulsa «Guardar sesión y cerrar»."), true);
                }
                page.loadState();
            } else {
                page.setWebMessage(detail || i18n("No se pudo abrir la ventana de inicio de sesión."), false);
            }
        }, 30000);
    }

    function webSyncNow() {
        if (page.webBusy) return;
        page.webBusy = true;
        page.setWebMessage("", true);
        Api.post(page.backendUrl, "/api/web/sync", {}, function(ok, status, data, detail) {
            page.webBusy = false;
            if (ok) {
                page.setWebMessage(i18n("Sincronizando la biblioteca de Google Fotos…"), true);
                page.loadState();
            } else {
                page.setWebMessage(detail || i18n("No se pudo iniciar la sincronización."), false);
            }
        });
    }

    function doWebDisconnect() {
        if (page.webBusy) return;
        page.webBusy = true;
        page.setWebMessage("", true);
        Api.post(page.backendUrl, "/api/web/disconnect", {}, function(ok, status, data, detail) {
            page.webBusy = false;
            if (ok && data) {
                var removed = Number(data.photos_removed || 0);
                page.setWebMessage(i18n("Sesión cerrada. Se quitaron %1 fotos del modo web.", removed), true);
                page.loadState();
            } else {
                page.setWebMessage(detail || i18n("No se pudo cerrar la sesión."), false);
            }
        }, 30000);
    }

    // --- álbumes compartidos
    function addAlbum() {
        var url = String(albumUrlField.text || "").trim();
        if (!url || page.addingAlbum) return;
        page.addingAlbum = true;
        page.setAlbumMessage("", true);
        Api.post(page.backendUrl, "/api/albums", { url: url }, function(ok, status, data, detail) {
            page.addingAlbum = false;
            if (ok) {
                albumUrlField.text = "";
                page.setAlbumMessage(i18n("Álbum añadido. Leyendo sus fotos…"), true);
                page.loadState();
            } else {
                page.setAlbumMessage(detail || i18n("No se pudo añadir el álbum."), false);
            }
        });
    }

    function syncAlbum(albumId) {
        page.setAlbumMessage("", true);
        Api.post(page.backendUrl, "/api/albums/" + encodeURIComponent(albumId) + "/sync", {}, function(ok, status, data, detail) {
            if (ok) {
                page.setAlbumMessage(i18n("Sincronizando el álbum…"), true);
                page.loadState();
            } else {
                page.setAlbumMessage(detail || i18n("No se pudo sincronizar el álbum."), false);
            }
        });
    }

    function doRemoveAlbum() {
        var album = page.pendingAlbum;
        if (!album) return;
        Api.del(page.backendUrl, "/api/albums/" + encodeURIComponent(album.id), function(ok, status, data, detail) {
            if (ok) {
                var removed = Number((data && data.photos_removed) || 0);
                page.setAlbumMessage(i18n("Álbum quitado (%1 fotos eliminadas del marco).", removed), true);
            } else {
                page.setAlbumMessage(detail || i18n("No se pudo quitar el álbum."), false);
            }
            page.pendingAlbum = null;
            page.loadState();
        });
    }

    function syncAll() {
        if (page.syncBusy) return;
        page.syncBusy = true;
        page.setSyncMessage("", true);
        Api.post(page.backendUrl, "/api/sync", {}, function(ok, status, data, detail) {
            page.syncBusy = false;
            if (ok) {
                page.setSyncMessage(i18n("Sincronización iniciada."), true);
                page.loadState();
            } else {
                page.setSyncMessage(detail || i18n("No se pudo iniciar la sincronización."), false);
            }
        });
    }

    // --- Picker
    function savePickerCredentials() {
        var clientId = String(pickerIdField.text || "").trim();
        var secret = String(pickerSecretField.text || "").trim();
        if (page.savingPickerCreds) return;
        if (!clientId) {
            page.setPickerCredsMessage(i18n("Escribe el ID de cliente de OAuth."), false);
            return;
        }
        if (!page.pickerHasSecret && !secret) {
            page.setPickerCredsMessage(i18n("Escribe también el secreto de cliente."), false);
            return;
        }
        var patch = { picker: { client_id: clientId } };
        if (secret) patch.picker.client_secret = secret;
        page.savingPickerCreds = true;
        page.setPickerCredsMessage("", true);
        Api.patch(page.backendUrl, "/api/config", patch, function(ok, status, data, detail) {
            page.savingPickerCreds = false;
            if (ok && data) {
                page.cfg = data;
                page.pickerHasSecret = !!(data.picker && data.picker.has_client_secret);
                pickerIdField.text = (data.picker && data.picker.client_id) || "";
                pickerSecretField.text = "";
                page.setPickerCredsMessage(i18n("Credenciales guardadas en este equipo."), true);
                page.loadState();
            } else {
                page.setPickerCredsMessage(detail || i18n("No se pudieron guardar las credenciales."), false);
            }
        });
    }

    function startPicker() {
        if (page.pickerBusy) return;
        page.pickerBusy = true;
        page.setPickerMessage("", true);
        Api.post(page.backendUrl, "/api/picker/start", {}, function(ok, status, data, detail) {
            page.pickerBusy = false;
            if (ok) {
                if (data && data.job) page.job = data.job;
                page.setPickerMessage(i18n("Abriendo Google Fotos en el navegador…"), true);
                page.loadState();
            } else {
                page.setPickerMessage(detail || i18n("No se pudo iniciar la selección de fotos."), false);
            }
        });
    }

    function cancelPicker() {
        if (page.pickerBusy) return;
        page.pickerBusy = true;
        Api.post(page.backendUrl, "/api/picker/cancel", {}, function(ok, status, data, detail) {
            page.pickerBusy = false;
            if (ok && data && data.job) {
                page.job = data.job;
                page.setPickerMessage(i18n("Selección cancelada."), true);
            } else if (!ok) {
                page.setPickerMessage(detail || i18n("No se pudo cancelar la selección."), false);
            }
            page.loadState();
        });
    }

    function doDisconnectPicker() {
        if (page.pickerBusy) return;
        page.pickerBusy = true;
        Api.post(page.backendUrl, "/api/picker/disconnect", {}, function(ok, status, data, detail) {
            page.pickerBusy = false;
            if (ok) {
                page.setPickerMessage(i18n("Desconectado de Google Fotos. Las fotos ya importadas se conservan."), true);
                page.loadState();
            } else {
                page.setPickerMessage(detail || i18n("No se pudo desconectar."), false);
            }
        });
    }

    function doClearPicker() {
        if (page.pickerBusy) return;
        page.pickerBusy = true;
        Api.post(page.backendUrl, "/api/picker/clear", {}, function(ok, status, data, detail) {
            page.pickerBusy = false;
            if (ok && data) {
                page.setPickerMessage(i18n("Se borraron %1 fotos importadas con Picker.", Number(data.removed || 0)), true);
                page.loadState();
            } else {
                page.setPickerMessage(detail || i18n("No se pudieron borrar las fotos importadas."), false);
            }
        });
    }

    Component.onCompleted: {
        page.reloadAll();
    }

    // Actualización periódica mientras la página está visible: progreso de
    // sincronización, ventana de inicio de sesión, trabajos de Picker, etc.
    Timer {
        interval: 1500
        repeat: true
        running: page.visible
        onTriggered: page.loadState()
    }

    onBackendUrlChanged: {
        page.loadedConfig = false;
        page.loadedState = false;
        page.reloadAll();
    }

    // ------------------------------------------------------ diálogos de confirmación
    Kirigami.PromptDialog {
        id: webDisconnectDialog
        title: i18n("¿Desconectar el modo web?")
        subtitle: i18n("Se borrarán la sesión guardada y las fotos del modo web de este equipo. Podrás volver a iniciar sesión cuando quieras.")
        standardButtons: Kirigami.Dialog.Ok | Kirigami.Dialog.Cancel
        onAccepted: page.doWebDisconnect()
    }

    Kirigami.PromptDialog {
        id: removeAlbumDialog
        title: i18n("¿Quitar el álbum?")
        subtitle: page.pendingAlbum
            ? i18n("Se quitará «%1» y sus %2 fotos del marco. El álbum en Google Fotos no se modifica.",
                   String(page.pendingAlbum.title || ""), Api.formatNumber(page.pendingAlbum.photo_count || 0))
            : ""
        standardButtons: Kirigami.Dialog.Ok | Kirigami.Dialog.Cancel
        onAccepted: page.doRemoveAlbum()
    }

    Kirigami.PromptDialog {
        id: pickerDisconnectDialog
        title: i18n("¿Desconectar Google Fotos (Picker)?")
        subtitle: i18n("Se borrará la autorización guardada en este equipo. Las fotos ya importadas se conservan y se siguen viendo.")
        standardButtons: Kirigami.Dialog.Ok | Kirigami.Dialog.Cancel
        onAccepted: page.doDisconnectPicker()
    }

    Kirigami.PromptDialog {
        id: pickerClearDialog
        title: i18n("¿Borrar las fotos importadas?")
        subtitle: i18n("Se borrarán las %1 fotos importadas con Picker y sus copias locales. Los álbumes compartidos y el modo web no se tocan.",
                       Api.formatNumber(page.pickerImported))
        standardButtons: Kirigami.Dialog.Ok | Kirigami.Dialog.Cancel
        onAccepted: page.doClearPicker()
    }

    // ------------------------------------------------------------- interfaz
    ColumnLayout {
        spacing: Kirigami.Units.largeSpacing

        // ============================================================ resumen
        Rectangle {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            implicitHeight: summaryLayout.implicitHeight + Kirigami.Units.largeSpacing * 2
            radius: Kirigami.Units.cornerRadius
            color: page.cardColor
            border.width: 1
            border.color: page.subtleColor

            ColumnLayout {
                id: summaryLayout
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Kirigami.Units.largeSpacing
                spacing: Kirigami.Units.smallSpacing

                QQC.Label {
                    Layout.fillWidth: true
                    text: page.connectionFailed
                        ? i18n("Servicio local no disponible")
                        : i18n("%1 fotos listas para el marco", Api.formatNumber(page.state.photos || 0))
                    font.weight: Font.DemiBold
                    font.pointSize: Math.round(Kirigami.Theme.defaultFont.pointSize * 1.15)
                    wrapMode: Text.WordWrap
                }

                QQC.Label {
                    Layout.fillWidth: true
                    visible: !page.connectionFailed && page.loadedState
                    text: i18n("Álbumes compartidos: %1 · Picker: %2 · Modo web: %3",
                               Api.formatNumber(page.state.shared_photos || 0),
                               Api.formatNumber(page.state.picker_photos || 0),
                               Api.formatNumber(page.state.web_photos || 0))
                    font: Kirigami.Theme.smallFont
                    opacity: 0.8
                    wrapMode: Text.WordWrap
                }

                Kirigami.InlineMessage {
                    Layout.fillWidth: true
                    visible: page.connectionFailed
                    type: Kirigami.MessageType.Error
                    text: i18n("No se pudo conectar con el servicio Marco de Fotos en %1. %2 Comprueba que está en marcha (systemctl --user status photoframe).",
                               page.backendUrl, page.connectionError)
                }

                QQC.Label {
                    Layout.fillWidth: true
                    visible: page.syncing
                    text: page.syncInfo.message ? String(page.syncInfo.message) : i18n("Sincronizando…")
                    font: Kirigami.Theme.smallFont
                    color: Kirigami.Theme.neutralTextColor
                    wrapMode: Text.WordWrap
                }

                Kirigami.InlineMessage {
                    Layout.fillWidth: true
                    visible: page.syncErrorsText !== ""
                    type: Kirigami.MessageType.Error
                    text: page.syncErrorsText
                }

                Flow {
                    Layout.fillWidth: true
                    spacing: Kirigami.Units.smallSpacing

                    QQC.Button {
                        icon.name: "view-refresh"
                        text: page.syncBusy ? i18n("Iniciando…") : i18n("Sincronizar todo")
                        enabled: !page.syncBusy && !page.syncing && page.loadedState && !page.connectionFailed
                        onClicked: page.syncAll()
                    }
                    QQC.Button {
                        icon.name: "view-fullscreen"
                        text: i18n("Abrir a pantalla completa")
                        enabled: page.loadedState && !page.connectionFailed
                        onClicked: {
                            Api.post(page.backendUrl, "/api/frame/open", { fullscreen: true }, function(ok, status, data, detail) {
                                if (!ok) page.setSyncMessage(detail || i18n("No se pudo abrir la pantalla completa."), false);
                                else page.setSyncMessage(i18n("Pantalla completa abierta."), true);
                            });
                        }
                    }
                }

                QQC.Label {
                    Layout.fillWidth: true
                    visible: page.syncMessage !== ""
                    text: page.syncMessage
                    font: Kirigami.Theme.smallFont
                    color: page.syncMessageOk ? Kirigami.Theme.positiveTextColor : Kirigami.Theme.negativeTextColor
                    wrapMode: Text.WordWrap
                }
            }
        }

        // ============================================================ modo web
        Rectangle {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            implicitHeight: webLayout.implicitHeight + Kirigami.Units.largeSpacing * 2
            radius: Kirigami.Units.cornerRadius
            color: page.cardColor
            border.width: 1
            border.color: page.subtleColor

            ColumnLayout {
                id: webLayout
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Kirigami.Units.largeSpacing
                spacing: Kirigami.Units.smallSpacing

                QQC.Label {
                    Layout.fillWidth: true
                    text: i18n("Cuenta de Google (modo web)")
                    font.weight: Font.DemiBold
                    font.pointSize: Math.round(Kirigami.Theme.defaultFont.pointSize * 1.15)
                }

                QQC.Label {
                    Layout.fillWidth: true
                    text: i18n("Inicia sesión en Google Fotos una sola vez para usar toda tu biblioteca. El marco solo guarda la lista de fotos y le pide a Google cada foto al mostrarla: no descarga la galería y el pase de diapositivas sigue siendo nativo, así que gasta muy poca memoria.")
                    font: Kirigami.Theme.smallFont
                    opacity: 0.8
                    wrapMode: Text.WordWrap
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: Kirigami.Units.smallSpacing

                    Rectangle {
                        Layout.preferredWidth: Kirigami.Units.iconSizes.small * 0.6
                        Layout.preferredHeight: Kirigami.Units.iconSizes.small * 0.6
                        Layout.alignment: Qt.AlignVCenter
                        radius: width / 2
                        color: page.webSyncing
                            ? Kirigami.Theme.neutralTextColor
                            : (page.webConnected ? Kirigami.Theme.positiveTextColor : Kirigami.Theme.disabledTextColor)
                    }
                    QQC.Label {
                        Layout.fillWidth: true
                        text: page.webStatusText
                        wrapMode: Text.WordWrap
                        font.weight: Font.Medium
                    }
                }

                QQC.Label {
                    Layout.fillWidth: true
                    visible: page.webSyncing
                    text: page.webProgressText
                    font: Kirigami.Theme.smallFont
                    color: Kirigami.Theme.neutralTextColor
                    wrapMode: Text.WordWrap
                }

                Kirigami.InlineMessage {
                    Layout.fillWidth: true
                    visible: page.webLoginOpen
                    type: Kirigami.MessageType.Information
                    text: i18n("La ventana de inicio de sesión está abierta. Inicia sesión en Google en esa ventana y pulsa «Guardar sesión y cerrar»: el marco empezará a leer tus fotos automáticamente.")
                }

                Kirigami.InlineMessage {
                    Layout.fillWidth: true
                    visible: page.webWarningText !== ""
                    type: Kirigami.MessageType.Warning
                    text: page.webWarningText
                }

                Kirigami.InlineMessage {
                    Layout.fillWidth: true
                    visible: page.webMessage !== ""
                    type: page.webMessageOk ? Kirigami.MessageType.Positive : Kirigami.MessageType.Error
                    text: page.webMessage
                }

                Flow {
                    Layout.fillWidth: true
                    spacing: Kirigami.Units.smallSpacing

                    QQC.Button {
                        icon.name: "dialog-password"
                        text: page.webActionLabel
                        enabled: !page.webBusy && page.loadedState && !page.connectionFailed
                        onClicked: page.webLogin()
                    }
                    QQC.Button {
                        icon.name: "view-refresh"
                        text: i18n("Sincronizar ahora")
                        enabled: page.webConnected && !page.webSyncing && !page.syncBusy && !page.webBusy && page.loadedState
                        onClicked: page.webSyncNow()
                    }
                    QQC.Button {
                        icon.name: "network-disconnect"
                        text: i18n("Desconectar")
                        enabled: (page.webConnected || Number(page.web.photo_count || 0) > 0) && !page.webBusy && page.loadedState
                        onClicked: webDisconnectDialog.open()
                    }
                }

                QQC.Label {
                    Layout.fillWidth: true
                    text: i18n("Este modo usa la API web interna (no documentada) de Google Fotos con tu propia sesión. Puede dejar de funcionar si Google la cambia; úsalo solo con tu cuenta y ten en cuenta los términos de servicio de Google.")
                    font: Kirigami.Theme.smallFont
                    opacity: 0.7
                    wrapMode: Text.WordWrap
                }
            }
        }

        // ==================================================== álbumes compartidos
        Rectangle {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            implicitHeight: albumsLayout.implicitHeight + Kirigami.Units.largeSpacing * 2
            radius: Kirigami.Units.cornerRadius
            color: page.cardColor
            border.width: 1
            border.color: page.subtleColor

            ColumnLayout {
                id: albumsLayout
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Kirigami.Units.largeSpacing
                spacing: Kirigami.Units.smallSpacing

                QQC.Label {
                    Layout.fillWidth: true
                    text: i18n("Álbumes compartidos")
                    font.weight: Font.DemiBold
                    font.pointSize: Math.round(Kirigami.Theme.defaultFont.pointSize * 1.15)
                }

                QQC.Label {
                    Layout.fillWidth: true
                    text: i18n("Añade enlaces de álbumes que hayas compartido como «Cualquier persona con el enlace». No requiere cuenta de Google y sirve para cualquier álbum público. El marco lee la lista de fotos y descarga solo la que se muestra.")
                    font: Kirigami.Theme.smallFont
                    opacity: 0.8
                    wrapMode: Text.WordWrap
                }

                QQC.Label {
                    Layout.fillWidth: true
                    visible: page.loadedState && page.albums.length === 0
                    text: i18n("Todavía no hay álbumes compartidos.")
                    font: Kirigami.Theme.smallFont
                    opacity: 0.7
                    wrapMode: Text.WordWrap
                }

                Repeater {
                    model: page.albums
                    delegate: Rectangle {
                        id: albumRow

                        Layout.fillWidth: true
                        implicitHeight: albumRowLayout.implicitHeight + Kirigami.Units.smallSpacing * 2
                        radius: Kirigami.Units.cornerRadius
                        color: Kirigami.Theme.backgroundColor
                        border.width: 1
                        border.color: page.subtleColor

                        RowLayout {
                            id: albumRowLayout
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.margins: Kirigami.Units.smallSpacing
                            spacing: Kirigami.Units.smallSpacing

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: Math.round(Kirigami.Units.smallSpacing / 3)

                                QQC.Label {
                                    Layout.fillWidth: true
                                    text: String(modelData.title || i18n("Álbum compartido"))
                                    font.weight: Font.Medium
                                    elide: Text.ElideRight
                                }
                                QQC.Label {
                                    Layout.fillWidth: true
                                    text: i18n("%1 · última sincronización: %2",
                                               i18np("%1 foto", "%1 fotos", Number(modelData.photo_count || 0)),
                                               Api.formatWhen(modelData.last_sync))
                                    font: Kirigami.Theme.smallFont
                                    opacity: 0.75
                                    elide: Text.ElideRight
                                }
                                QQC.Label {
                                    Layout.fillWidth: true
                                    visible: !!modelData.last_error
                                    text: String(modelData.last_error || "")
                                    font: Kirigami.Theme.smallFont
                                    color: Kirigami.Theme.negativeTextColor
                                    wrapMode: Text.WordWrap
                                }
                                QQC.Label {
                                    Layout.fillWidth: true
                                    visible: !!modelData.warning && !modelData.last_error
                                    text: String(modelData.warning || "")
                                    font: Kirigami.Theme.smallFont
                                    color: Kirigami.Theme.neutralTextColor
                                    wrapMode: Text.WordWrap
                                }
                            }

                            QQC.Button {
                                icon.name: "view-refresh"
                                text: i18n("Sincronizar")
                                enabled: page.loadedState && !page.syncing
                                onClicked: page.syncAlbum(modelData.id)
                            }
                            QQC.Button {
                                icon.name: "edit-delete"
                                text: i18n("Quitar")
                                enabled: page.loadedState
                                onClicked: {
                                    page.pendingAlbum = modelData;
                                    removeAlbumDialog.open();
                                }
                            }
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: Kirigami.Units.smallSpacing

                    QQC.TextField {
                        id: albumUrlField
                        Layout.fillWidth: true
                        placeholderText: "https://photos.app.goo.gl/…"
                        onAccepted: page.addAlbum()
                    }
                    QQC.Button {
                        icon.name: "list-add"
                        text: page.addingAlbum ? i18n("Añadiendo…") : i18n("Añadir álbum")
                        enabled: albumUrlField.text.trim() !== "" && !page.addingAlbum && page.loadedState
                        onClicked: page.addAlbum()
                    }
                }

                Kirigami.InlineMessage {
                    Layout.fillWidth: true
                    visible: page.albumMessage !== ""
                    type: page.albumMessageOk ? Kirigami.MessageType.Positive : Kirigami.MessageType.Error
                    text: page.albumMessage
                }
            }
        }

        // =============================================================== Picker
        Rectangle {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            implicitHeight: pickerLayout.implicitHeight + Kirigami.Units.largeSpacing * 2
            radius: Kirigami.Units.cornerRadius
            color: page.cardColor
            border.width: 1
            border.color: page.subtleColor

            ColumnLayout {
                id: pickerLayout
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Kirigami.Units.largeSpacing
                spacing: Kirigami.Units.smallSpacing

                QQC.Label {
                    Layout.fillWidth: true
                    text: i18n("Google Photos Picker (API oficial)")
                    font.weight: Font.DemiBold
                    font.pointSize: Math.round(Kirigami.Theme.defaultFont.pointSize * 1.15)
                }

                QQC.Label {
                    Layout.fillWidth: true
                    text: i18n("Elige hasta 2000 fotos con el selector oficial de Google y el marco guarda una copia local. Requiere un proyecto propio de Google Cloud con la Photos Picker API habilitada y un cliente OAuth de tipo «Aplicación de escritorio».")
                    font: Kirigami.Theme.smallFont
                    opacity: 0.8
                    wrapMode: Text.WordWrap
                }

                QQC.Label {
                    Layout.fillWidth: true
                    text: i18n("Estado: %1", page.pickerStatusText)
                    font.weight: Font.Medium
                    wrapMode: Text.WordWrap
                }

                QQC.Label {
                    Layout.fillWidth: true
                    text: i18n("Credenciales de tu proyecto de Google Cloud")
                    font: Kirigami.Theme.smallFont
                    opacity: 0.75
                }

                QQC.TextField {
                    id: pickerIdField
                    Layout.fillWidth: true
                    placeholderText: "1234567890-xxxxxxxx.apps.googleusercontent.com"
                }

                QQC.TextField {
                    id: pickerSecretField
                    Layout.fillWidth: true
                    echoMode: TextInput.Password
                    placeholderText: page.pickerHasSecret
                        ? i18n("•••••••••••• (guardado; déjalo vacío para no cambiarlo)")
                        : "GOCSPX-…"
                    onAccepted: page.savePickerCredentials()
                }

                QQC.Label {
                    Layout.fillWidth: true
                    text: page.pickerHasSecret
                        ? i18n("Hay un secreto guardado en este equipo (permisos 0600). Escríbelo solo si quieres reemplazarlo.")
                        : i18n("El secreto se guarda solo en este equipo (permisos 0600).")
                    font: Kirigami.Theme.smallFont
                    opacity: 0.75
                    wrapMode: Text.WordWrap
                }

                Flow {
                    Layout.fillWidth: true
                    spacing: Kirigami.Units.smallSpacing

                    QQC.Button {
                        icon.name: "document-save"
                        text: page.savingPickerCreds ? i18n("Guardando…") : i18n("Guardar credenciales")
                        enabled: !page.savingPickerCreds && page.loadedState && !page.connectionFailed
                        onClicked: page.savePickerCredentials()
                    }
                }

                Kirigami.InlineMessage {
                    Layout.fillWidth: true
                    visible: page.pickerCredsMessage !== ""
                    type: page.pickerCredsOk ? Kirigami.MessageType.Positive : Kirigami.MessageType.Error
                    text: page.pickerCredsMessage
                }

                Kirigami.InlineMessage {
                    Layout.fillWidth: true
                    visible: (page.job.state || "idle") !== "idle"
                    type: page.job.state === "error"
                        ? Kirigami.MessageType.Error
                        : (page.job.state === "done" ? Kirigami.MessageType.Positive : Kirigami.MessageType.Information)
                    text: page.jobTitle + (page.job.message ? " — " + String(page.job.message) : "")
                }

                QQC.Label {
                    Layout.fillWidth: true
                    visible: page.pickerJobProgress !== ""
                    text: page.pickerJobProgress
                    font: Kirigami.Theme.smallFont
                    opacity: 0.8
                    wrapMode: Text.WordWrap
                }

                QQC.Button {
                    Layout.fillWidth: true
                    visible: page.pickerLinkUrl !== ""
                    icon.name: "internet-web-browser"
                    text: page.pickerLinkLabel
                    onClicked: Qt.openUrlExternally(page.pickerLinkUrl)
                }

                Kirigami.SelectableLabel {
                    Layout.fillWidth: true
                    visible: page.pickerLinkUrl !== ""
                    text: page.pickerLinkUrl
                    font: Kirigami.Theme.smallFont
                    opacity: 0.7
                    wrapMode: Text.WrapAnywhere
                }

                Kirigami.InlineMessage {
                    Layout.fillWidth: true
                    visible: page.pickerMessage !== ""
                    type: page.pickerMessageOk ? Kirigami.MessageType.Positive : Kirigami.MessageType.Error
                    text: page.pickerMessage
                }

                Flow {
                    Layout.fillWidth: true
                    spacing: Kirigami.Units.smallSpacing

                    QQC.Button {
                        icon.name: "insert-image"
                        text: page.pickerBusy ? i18n("Un momento…") : i18n("Elegir fotos e importar")
                        enabled: page.pickerHasClient && !page.jobActive && !page.pickerBusy && page.loadedState
                        onClicked: page.startPicker()
                    }
                    QQC.Button {
                        icon.name: "process-stop"
                        text: i18n("Cancelar selección")
                        visible: page.jobActive
                        enabled: !page.pickerBusy
                        onClicked: page.cancelPicker()
                    }
                    QQC.Button {
                        icon.name: "network-disconnect"
                        text: i18n("Desconectar")
                        visible: page.pickerConnected
                        enabled: !page.jobActive && !page.pickerBusy
                        onClicked: pickerDisconnectDialog.open()
                    }
                    QQC.Button {
                        icon.name: "edit-clear-history"
                        text: i18n("Borrar fotos importadas (%1)", Api.formatNumber(page.pickerImported))
                        visible: page.pickerImported > 0
                        enabled: !page.jobActive && !page.pickerBusy
                        onClicked: pickerClearDialog.open()
                    }
                }

                QQC.Label {
                    Layout.fillWidth: true
                    text: i18n("Las fotos importadas con Picker se guardan como copias locales en el equipo y no necesitan volver a sincronizarse. La guía paso a paso para crear el proyecto de Google Cloud está en el asistente web y en docs/GOOGLE_PICKER.md.")
                    font: Kirigami.Theme.smallFont
                    opacity: 0.7
                    wrapMode: Text.WordWrap
                }
            }
        }
    }
}
