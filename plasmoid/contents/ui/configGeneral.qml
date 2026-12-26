// Configuración general del widget: dirección del servicio local,
// sincronización, caché, estado y atajos. El resto de ajustes están en las
// pestañas Fotos, Aspecto y Clima de esta misma ventana.
import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kcmutils as KCM
import "configApi.js" as Api

KCM.SimpleKCM {
    id: page

    property alias cfg_backendUrl: backendField.text

    readonly property string effectiveUrl: page.normalizeUrl(backendField.text)
    readonly property int contentMaxWidth: Kirigami.Units.gridUnit * 46
    readonly property color subtleColor: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.14)
    readonly property color cardColor: Kirigami.Theme.alternateBackgroundColor

    property string probeStatus: ""
    property bool probeOk: false
    property bool probeBusy: false

    property bool loading: true
    property bool loaded: false
    property string loadError: ""
    property bool saving: false
    property string savedText: ""
    property string saveError: ""

    property bool updatesLoading: false
    property bool updatesApplying: false
    property string currentVersion: ""
    property string latestVersion: ""
    property bool updateAvailable: false
    property string updateError: ""
    property string updateMessage: ""

    function normalizeUrl(value) {
        return Api.normalizeUrl(value);
    }

    // ------------------------------------------------------------- servicio
    function probe() {
        page.probeBusy = true;
        page.probeStatus = i18n("Comprobando…");
        Api.get(page.effectiveUrl, "/api/state", function(ok, status, data, detail) {
            page.probeBusy = false;
            if (ok && data) {
                page.probeOk = true;
                var n = Number(data.photos) || 0;
                var albums = (data.albums && data.albums.length) ? data.albums.length : 0;
                var web = Number(data.web_photos) || 0;
                var picker = Number(data.picker_photos) || 0;
                if (n > 0) {
                    page.probeStatus = i18n("Servicio conectado: %1 · %2 compartidos · %3 modo web · %4 Picker.",
                                            i18np("%1 foto", "%1 fotos", n),
                                            i18np("%1 álbum", "%1 álbumes", albums),
                                            i18np("%1 foto", "%1 fotos", web),
                                            i18np("%1 foto", "%1 fotos", picker));
                } else {
                    page.probeStatus = i18n("Servicio conectado, pero todavía no hay fotos. Añádelas en la pestaña Fotos.");
                }
            } else {
                page.probeOk = false;
                page.probeStatus = i18n("No se pudo conectar con el servicio (%1).", detail || "error");
            }
        });
    }

    function openSettings() {
        Qt.openUrlExternally(page.effectiveUrl + "/");
    }

    function openFullscreen() {
        page.probeBusy = true;
        Api.post(page.effectiveUrl, "/api/frame/open", { fullscreen: true }, function(ok, status, data, detail) {
            page.probeBusy = false;
            if (ok) {
                page.probeOk = true;
                page.probeStatus = i18n("Pantalla completa abierta.");
            } else {
                page.probeOk = false;
                page.probeStatus = i18n("No se pudo abrir la pantalla completa: %1", detail || "error");
            }
        });
    }

    // --------------------------------------------------- sincronización / caché
    Timer {
        id: saveTimer
        interval: 450
        repeat: false
        onTriggered: page.saveSettings()
    }

    function loadSettings() {
        Api.get(page.effectiveUrl, "/api/config", function(ok, status, data, detail) {
            if (!ok || !data) {
                page.loadError = detail || i18n("No se pudo leer la configuración del servicio local.");
                page.loading = false;
                return;
            }
            page.loading = true;
            syncSpin.value = Number(data.sync && data.sync.interval_minutes) || 360;
            cacheSpin.value = Number(data.cache && data.cache.max_mb) || 1024;
            if (data.updates) {
                autoCheckBox.checked = data.updates.auto_check !== false;
                autoUpdateBox.checked = data.updates.auto_update === true;
            }
            page.currentVersion = String(data.version || "");
            page.loading = false;
            page.loaded = true;
            page.loadError = "";
        });
    }

    function loadUpdatesStatus() {
        Api.get(page.effectiveUrl, "/api/updates/status", function(ok, status, data) {
            if (!ok || !data) return;
            page.currentVersion = String(data.current_version || page.currentVersion);
            page.latestVersion = String(data.latest_version || "");
            page.updateAvailable = data.update_available === true;
            page.updatesApplying = data.updating === true;
            if (data.last_error) page.updateError = String(data.last_error);
        });
    }

    function checkUpdates() {
        page.updatesLoading = true;
        page.updateError = "";
        page.updateMessage = "";
        Api.post(page.effectiveUrl, "/api/updates/check", {}, function(ok, status, data, detail) {
            page.updatesLoading = false;
            if (!ok || !data) {
                page.updateError = detail || i18n("No se pudo comprobar si hay actualizaciones.");
                return;
            }
            page.currentVersion = String(data.current_version || page.currentVersion);
            page.latestVersion = String(data.latest_version || "");
            page.updateAvailable = data.update_available === true;
            if (page.updateAvailable) {
                page.updateMessage = i18n("Nueva versión estable disponible: v%1", page.latestVersion);
            } else {
                page.updateMessage = i18n("Tienes la última versión estable (v%1).", page.currentVersion);
            }
        });
    }

    function applyUpdate() {
        page.updatesApplying = true;
        page.updateError = "";
        page.updateMessage = i18n("Descargando e instalando la actualización estable…");
        Api.post(page.effectiveUrl, "/api/updates/apply", {}, function(ok, status, data, detail) {
            if (!ok) {
                page.updatesApplying = false;
                page.updateError = detail || i18n("No se pudo iniciar la actualización.");
                page.updateMessage = "";
                return;
            }
            page.updateMessage = i18n("Actualización en curso. El servicio y el widget se actualizarán en unos segundos.");
        });
    }

    function scheduleSave() {
        if (page.loading || !page.loaded) return;
        page.saveError = "";
        page.savedText = "";
        saveTimer.restart();
    }

    function saveSettings() {
        saveTimer.stop();
        if (!page.loaded) return;
        page.saving = true;
        page.saveError = "";
        page.savedText = "";
        var patch = {
            sync: { interval_minutes: Math.max(5, Math.min(10080, Math.round(syncSpin.value))) },
            cache: { max_mb: Math.max(64, Math.min(102400, Math.round(cacheSpin.value))) },
            updates: {
                auto_check: autoCheckBox.checked,
                auto_update: autoUpdateBox.checked
            }
        };
        Api.patch(page.effectiveUrl, "/api/config", patch, function(ok, status, data, detail) {
            page.saving = false;
            if (ok) {
                page.savedText = i18n("Cambios guardados");
            } else {
                page.saveError = detail || i18n("No se pudieron guardar los cambios.");
            }
        });
    }

    Component.onCompleted: {
        page.probe();
        page.loadSettings();
        page.loadUpdatesStatus();
    }
    onEffectiveUrlChanged: {
        page.probe();
        page.loaded = false;
        page.loadError = "";
        page.loadSettings();
    }

    // ------------------------------------------------------------- interfaz
    ColumnLayout {
        spacing: Kirigami.Units.largeSpacing

        // Cabecera con la versión instalada del widget
        RowLayout {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            spacing: Kirigami.Units.smallSpacing

            QQC.Label {
                text: i18n("Marco de Fotos")
                font.weight: Font.DemiBold
            }
            Item { Layout.fillWidth: true }
            QQC.Label {
                readonly property string widgetVer: (typeof plasmoid !== "undefined" && plasmoid.metaData && plasmoid.metaData.version)
                    ? String(plasmoid.metaData.version)
                    : page.currentVersion
                visible: widgetVer !== ""
                text: i18n("Versión del widget: v%1", widgetVer)
                font: Kirigami.Theme.smallFont
                opacity: 0.78
            }
        }

        // ============================================================ servicio
        Rectangle {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            implicitHeight: serviceForm.implicitHeight + Kirigami.Units.largeSpacing * 2
            radius: Kirigami.Units.cornerRadius
            color: page.cardColor
            border.width: 1
            border.color: page.subtleColor

            Kirigami.FormLayout {
                id: serviceForm
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Kirigami.Units.largeSpacing

                QQC.Label {
                    Kirigami.FormData.isSection: true
                    text: i18n("Servicio local")
                    font.weight: Font.DemiBold
                }

                QQC.TextField {
                    id: backendField
                    Kirigami.FormData.label: i18n("Dirección:")
                    placeholderText: "http://127.0.0.1:8765"
                    Layout.minimumWidth: Kirigami.Units.gridUnit * 18
                    onEditingFinished: {
                        var fixed = page.normalizeUrl(text);
                        if (fixed !== text) text = fixed;
                    }
                }

                QQC.Label {
                    Layout.fillWidth: true
                    Layout.maximumWidth: Kirigami.Units.gridUnit * 28
                    wrapMode: Text.WordWrap
                    font: Kirigami.Theme.smallFont
                    opacity: 0.75
                    text: i18n("Déjalo así salvo que hayas cambiado el puerto del servicio. Pulsa «Aplicar» para guardar la dirección en el widget; el resto de ajustes se guardan solos en el servicio.")
                }

                RowLayout {
                    Kirigami.FormData.label: i18n("Conexión:")
                    spacing: Kirigami.Units.smallSpacing
                    QQC.Button {
                        text: i18n("Probar")
                        icon.name: "network-connect"
                        enabled: !page.probeBusy
                        onClicked: page.probe()
                    }
                    QQC.Button {
                        text: i18n("Abrir a pantalla completa")
                        icon.name: "view-fullscreen"
                        enabled: !page.probeBusy
                        onClicked: page.openFullscreen()
                    }
                    QQC.Button {
                        text: i18n("Abrir asistente web")
                        icon.name: "settings-configure"
                        onClicked: page.openSettings()
                    }
                }

                QQC.Label {
                    visible: page.probeStatus !== ""
                    Layout.fillWidth: true
                    Layout.maximumWidth: Kirigami.Units.gridUnit * 28
                    wrapMode: Text.WordWrap
                    font: Kirigami.Theme.smallFont
                    color: page.probeOk ? Kirigami.Theme.positiveTextColor : Kirigami.Theme.negativeTextColor
                    text: page.probeStatus
                }
            }
        }

        // ================================================== sincronización y caché
        Rectangle {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            implicitHeight: syncForm.implicitHeight + Kirigami.Units.largeSpacing * 2
            radius: Kirigami.Units.cornerRadius
            color: page.cardColor
            border.width: 1
            border.color: page.subtleColor

            Kirigami.FormLayout {
                id: syncForm
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Kirigami.Units.largeSpacing

                QQC.Label {
                    Kirigami.FormData.isSection: true
                    text: i18n("Sincronización y caché")
                    font.weight: Font.DemiBold
                }

                RowLayout {
                    Kirigami.FormData.label: i18n("Resincronizar cada:")
                    spacing: Kirigami.Units.smallSpacing
                    QQC.SpinBox {
                        id: syncSpin
                        from: 5
                        to: 10080
                        stepSize: 30
                        editable: true
                        value: 360
                        onValueChanged: page.scheduleSave()
                    }
                    QQC.Label {
                        text: i18n("minutos")
                    }
                }

                QQC.Label {
                    Layout.fillWidth: true
                    Layout.maximumWidth: Kirigami.Units.gridUnit * 28
                    wrapMode: Text.WordWrap
                    font: Kirigami.Theme.smallFont
                    opacity: 0.75
                    text: i18n("Entre 5 minutos y 7 días (10080). Google caduca las direcciones de las fotos de los álbumes compartidos y del modo web, por eso hay que volver a leer la lista de vez en cuando. Cada 360 minutos (6 horas) es un buen equilibrio. Las fotos importadas con Picker no necesitan resincronizarse.")
                }

                RowLayout {
                    Kirigami.FormData.label: i18n("Caché de imágenes:")
                    spacing: Kirigami.Units.smallSpacing
                    QQC.SpinBox {
                        id: cacheSpin
                        from: 64
                        to: 102400
                        stepSize: 64
                        editable: true
                        value: 1024
                        onValueChanged: page.scheduleSave()
                    }
                    QQC.Label {
                        text: i18n("MB")
                    }
                }

                QQC.Label {
                    Layout.fillWidth: true
                    Layout.maximumWidth: Kirigami.Units.gridUnit * 28
                    wrapMode: Text.WordWrap
                    font: Kirigami.Theme.smallFont
                    opacity: 0.75
                    text: i18n("Guarda copias redimensionadas para que el cambio de foto sea instantáneo. Al superar el límite se borran las menos usadas. Mínimo 64 MB.")
                }

                QQC.Label {
                    visible: page.savedText !== "" || page.saving
                    text: page.saving ? i18n("Guardando…") : page.savedText
                    font: Kirigami.Theme.smallFont
                    color: Kirigami.Theme.positiveTextColor
                }

                Kirigami.InlineMessage {
                    Layout.fillWidth: true
                    visible: page.loadError !== "" || page.saveError !== ""
                    type: Kirigami.MessageType.Error
                    text: page.loadError !== "" ? page.loadError : page.saveError
                }
            }
        }

        // ====================================================== actualizaciones
        Rectangle {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            implicitHeight: updatesLayout.implicitHeight + Kirigami.Units.largeSpacing * 2
            radius: Kirigami.Units.cornerRadius
            color: page.cardColor
            border.width: 1
            border.color: page.subtleColor

            ColumnLayout {
                id: updatesLayout
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Kirigami.Units.largeSpacing
                spacing: Kirigami.Units.smallSpacing

                QQC.Label {
                    Layout.fillWidth: true
                    text: i18n("Actualizaciones (GitHub Releases)")
                    font.weight: Font.DemiBold
                }

                QQC.Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font: Kirigami.Theme.smallFont
                    opacity: 0.85
                    text: page.currentVersion !== ""
                        ? (page.updateAvailable && page.latestVersion !== ""
                            ? i18n("Versión instalada: v%1 · Nueva versión estable disponible: v%2", page.currentVersion, page.latestVersion)
                            : i18n("Versión instalada: v%1", page.currentVersion))
                        : i18n("Solo se comprueban versiones estables publicadas en el repositorio oficial.")
                }

                QQC.CheckBox {
                    id: autoCheckBox
                    text: i18n("Buscar actualizaciones automáticamente")
                    checked: true
                    onToggled: page.scheduleSave()
                }

                QQC.CheckBox {
                    id: autoUpdateBox
                    text: i18n("Actualizar automáticamente cuando salga una versión estable nueva")
                    checked: false
                    onToggled: page.scheduleSave()
                }

                Flow {
                    Layout.fillWidth: true
                    spacing: Kirigami.Units.smallSpacing

                    QQC.Button {
                        icon.name: "view-refresh"
                        text: page.updatesLoading ? i18n("Buscando…") : i18n("Buscar actualizaciones")
                        enabled: !page.updatesLoading && !page.updatesApplying && page.loaded
                        onClicked: page.checkUpdates()
                    }

                    QQC.Button {
                        icon.name: "download"
                        text: page.updatesApplying ? i18n("Actualizando…") : i18n("Actualizar ahora")
                        enabled: page.updateAvailable && !page.updatesApplying && !page.updatesLoading
                        onClicked: page.applyUpdate()
                    }
                }

                Kirigami.InlineMessage {
                    Layout.fillWidth: true
                    visible: page.updateMessage !== "" || page.updateError !== ""
                    type: page.updateError !== "" ? Kirigami.MessageType.Error : (page.updateAvailable ? Kirigami.MessageType.Information : Kirigami.MessageType.Positive)
                    text: page.updateError !== "" ? page.updateError : page.updateMessage
                }
            }
        }

        // ================================================================ ayuda
        Rectangle {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            implicitHeight: helpLayout.implicitHeight + Kirigami.Units.largeSpacing * 2
            radius: Kirigami.Units.cornerRadius
            color: page.cardColor
            border.width: 1
            border.color: page.subtleColor

            ColumnLayout {
                id: helpLayout
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Kirigami.Units.largeSpacing
                spacing: Kirigami.Units.smallSpacing

                QQC.Label {
                    Layout.fillWidth: true
                    text: i18n("Cómo se usa el marco")
                    font.weight: Font.DemiBold
                }

                QQC.Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font: Kirigami.Theme.smallFont
                    text: i18n("En el widget: la rueda del ratón o los botones cambian de foto, y un doble clic abre la ventana a pantalla completa. Si el widget está en el panel, un doble clic en su icono también abre la pantalla completa.\n\nEn la ventana a pantalla completa: ← y → cambian de foto, Espacio pausa, F alterna pantalla completa y Esc cierra. Al mover el ratón aparecen los controles.")
                }

                QQC.Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font: Kirigami.Theme.smallFont
                    opacity: 0.75
                    text: i18n("Las tres formas de conseguir fotos (modo web, álbumes compartidos y Picker), el aspecto y el clima se configuran en las pestañas Fotos, Aspecto y Clima de esta ventana, o en el asistente web del servicio local.")
                }
            }
        }
    }
}
