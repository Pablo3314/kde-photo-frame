// Clima del marco: activación, ubicación (detectada por IP o manual) y previsión actual.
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

    property bool loading: true
    property bool loaded: false
    property string loadError: ""
    property bool enabled: false

    property bool saving: false
    property string savedText: ""
    property string formError: ""

    property bool locating: false
    property string locateMessage: ""
    property bool locateMessageOk: false

    property bool weatherLoading: false
    property var weatherData: null
    property string weatherError: ""

    readonly property string weatherIconName: {
        var w = page.weatherData;
        if (!page.enabled || !w || w.available !== true) return "";
        var icon = String(w.icon || "cloud");
        if (w.is_day === false && (icon === "sun" || icon === "partly")) {
            return icon === "sun" ? "weather-clear-night" : "weather-few-clouds-night";
        }
        var map = {
            "sun": "weather-clear",
            "partly": "weather-few-clouds",
            "cloud": "weather-clouds",
            "fog": "weather-fog",
            "rain": "weather-showers",
            "snow": "weather-snow",
            "showers": "weather-showers-scattered",
            "thunder": "weather-storm"
        };
        return map[icon] || "weather-clouds";
    }

    readonly property string weatherPreview: {
        if (!page.enabled) return i18n("El clima está desactivado. Actívalo arriba para verlo en el marco.");
        if (page.weatherLoading && page.weatherData === null) return i18n("Consultando el tiempo…");
        var w = page.weatherData;
        if (!w) return page.weatherError !== "" ? page.weatherError : i18n("Pulsa «Actualizar clima» para consultar el tiempo.");
        if (w.available === false) {
            return String(w.error || page.weatherError || i18n("No se pudo obtener el clima."));
        }
        if (w.available === true) {
            var parts = [];
            parts.push(Math.round(Number(w.temperature)) + "° " + String(w.description || ""));
            if (w.place) parts.push(String(w.place));
            if (w.stale) parts.push(i18n("(datos en caché)"));
            return parts.join(" · ");
        }
        return String(w.error || i18n("El clima todavía no está disponible."));
    }

    function load() {
        Api.get(page.backendUrl, "/api/config", function(ok, status, data, detail) {
            if (!ok || !data || !data.weather) {
                page.loadError = detail || i18n("No se pudo leer la configuración del servicio local.");
                page.loading = false;
                return;
            }
            var w = data.weather;
            page.loading = true;
            page.enabled = w.enabled === true;
            latField.text = (w.latitude === null || w.latitude === undefined) ? "" : String(w.latitude);
            lonField.text = (w.longitude === null || w.longitude === undefined) ? "" : String(w.longitude);
            placeField.text = String(w.place || "");
            page.loading = false;
            page.loaded = true;
            page.loadError = "";
            page.loadWeather(false);
        });
    }

    function collectWeather() {
        var lat = Api.parseCoordinate(latField.text);
        var lon = Api.parseCoordinate(lonField.text);
        var latEmpty = String(latField.text || "").trim() === "";
        var lonEmpty = String(lonField.text || "").trim() === "";
        if (isNaN(lat) || isNaN(lon)) {
            page.formError = i18n("La latitud y la longitud deben ser números (por ejemplo, 40.4168 y -3.7038).");
            return null;
        }
        if (latEmpty !== lonEmpty) {
            page.formError = i18n("Escribe la latitud y la longitud, o deja las dos casillas vacías.");
            return null;
        }
        if (lat !== null && (lat < -90 || lat > 90)) {
            page.formError = i18n("La latitud debe estar entre -90 y 90.");
            return null;
        }
        if (lon !== null && (lon < -180 || lon > 180)) {
            page.formError = i18n("La longitud debe estar entre -180 y 180.");
            return null;
        }
        var place = String(placeField.text || "").trim();
        if (place.length > 120) place = place.slice(0, 120);
        return { enabled: page.enabled, latitude: lat, longitude: lon, place: place };
    }

    function save(forceWeather) {
        if (page.saving || page.loading) return;
        var weather = page.collectWeather();
        if (weather === null) {
            page.savedText = "";
            return;
        }
        page.formError = "";
        page.saving = true;
        page.savedText = "";
        Api.patch(page.backendUrl, "/api/config", { weather: weather }, function(ok, status, data, detail) {
            page.saving = false;
            if (ok) {
                page.savedText = i18n("Cambios guardados");
                if (forceWeather === true || page.enabled) page.loadWeather(forceWeather === true);
            } else {
                page.formError = detail || i18n("No se pudieron guardar los cambios.");
            }
        });
    }

    function locate() {
        if (page.locating) return;
        page.locating = true;
        page.locateMessage = "";
        page.formError = "";
        Api.post(page.backendUrl, "/api/weather/locate", {}, function(ok, status, data, detail) {
            page.locating = false;
            if (ok && data) {
                if (data.latitude !== undefined && data.latitude !== null) latField.text = String(data.latitude);
                if (data.longitude !== undefined && data.longitude !== null) lonField.text = String(data.longitude);
                if (data.place) placeField.text = String(data.place);
                page.locateMessage = i18n("Ubicación detectada: %1. Se ha guardado automáticamente.", String(data.place || i18n("ubicación aproximada")));
                page.locateMessageOk = true;
                page.save(true);
            } else {
                page.locateMessage = detail || i18n("No se pudo detectar la ubicación.");
                page.locateMessageOk = false;
            }
        }, 30000);
    }

    function loadWeather(force) {
        if (!page.enabled && force !== true) {
            page.weatherData = null;
            page.weatherError = "";
            return;
        }
        page.weatherLoading = true;
        page.weatherError = "";
        Api.get(page.backendUrl, "/api/weather" + (force === true ? "?force=1" : ""), function(ok, status, data, detail) {
            page.weatherLoading = false;
            if (ok && data) {
                page.weatherData = data;
            } else {
                page.weatherError = detail || i18n("No se pudo consultar el clima.");
            }
        });
    }

    Component.onCompleted: page.load()
    onBackendUrlChanged: {
        page.loaded = false;
        page.loadError = "";
        page.weatherData = null;
        page.load();
    }

    // ------------------------------------------------------------- interfaz
    ColumnLayout {
        spacing: Kirigami.Units.largeSpacing

        Kirigami.InlineMessage {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            visible: page.loadError !== ""
            type: Kirigami.MessageType.Error
            text: page.loadError
        }

        // ============================================================ ubicación
        Rectangle {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            implicitHeight: weatherForm.implicitHeight + Kirigami.Units.largeSpacing * 2
            radius: Kirigami.Units.cornerRadius
            color: page.cardColor
            border.width: 1
            border.color: page.subtleColor

            Kirigami.FormLayout {
                id: weatherForm
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Kirigami.Units.largeSpacing

                QQC.Label {
                    Kirigami.FormData.isSection: true
                    text: i18n("Ubicación y activación")
                    font.weight: Font.DemiBold
                }

                QQC.CheckBox {
                    id: enabledCheck
                    Kirigami.FormData.label: i18n("Clima:")
                    text: i18n("Mostrar el tiempo en el marco")
                    checked: page.enabled
                    onToggled: {
                        page.enabled = checked;
                        page.save(false);
                    }
                }

                QQC.Label {
                    Layout.fillWidth: true
                    Layout.maximumWidth: Kirigami.Units.gridUnit * 28
                    text: i18n("El tiempo se consulta a Open-Meteo, que no necesita clave de API. Puedes detectar tu ubicación por la dirección IP (es aproximada) o escribir las coordenadas exactas.")
                    font: Kirigami.Theme.smallFont
                    opacity: 0.75
                    wrapMode: Text.WordWrap
                }

                RowLayout {
                    Kirigami.FormData.label: i18n("Detección:")
                    spacing: Kirigami.Units.smallSpacing
                    QQC.Button {
                        icon.name: "mark-location"
                        text: page.locating ? i18n("Detectando…") : i18n("Detectar mi ubicación")
                        enabled: !page.locating && !page.saving && page.loaded
                        onClicked: page.locate()
                    }
                    QQC.Label {
                        text: i18n("Usa tu IP pública para estimar ciudad y coordenadas.")
                        font: Kirigami.Theme.smallFont
                        opacity: 0.7
                        wrapMode: Text.WordWrap
                    }
                }

                RowLayout {
                    Kirigami.FormData.label: i18n("Coordenadas:")
                    spacing: Kirigami.Units.smallSpacing

                    QQC.TextField {
                        id: latField
                        Layout.fillWidth: true
                        Layout.maximumWidth: Kirigami.Units.gridUnit * 11
                        placeholderText: i18n("Latitud (ej. 40.4168)")
                        inputMethodHints: Qt.ImhFormattedNumbersOnly
                        onEditingFinished: page.save(false)
                    }
                    QQC.TextField {
                        id: lonField
                        Layout.fillWidth: true
                        Layout.maximumWidth: Kirigami.Units.gridUnit * 11
                        placeholderText: i18n("Longitud (ej. -3.7038)")
                        inputMethodHints: Qt.ImhFormattedNumbersOnly
                        onEditingFinished: page.save(false)
                    }
                }

                QQC.TextField {
                    id: placeField
                    Kirigami.FormData.label: i18n("Lugar:")
                    Layout.fillWidth: true
                    Layout.maximumWidth: Kirigami.Units.gridUnit * 22
                    placeholderText: i18n("Nombre del lugar (opcional, ej. Madrid)")
                    maximumLength: 120
                    onEditingFinished: page.save(false)
                }

                Flow {
                    Layout.fillWidth: true
                    spacing: Kirigami.Units.smallSpacing

                    QQC.Button {
                        icon.name: "document-save"
                        text: page.saving ? i18n("Guardando…") : i18n("Guardar y actualizar")
                        highlighted: true
                        enabled: !page.saving && !page.locating && page.loaded
                        onClicked: page.save(true)
                    }
                    QQC.Label {
                        visible: page.savedText !== ""
                        text: page.savedText
                        color: Kirigami.Theme.positiveTextColor
                        font: Kirigami.Theme.smallFont
                    }
                }

                Kirigami.InlineMessage {
                    Layout.fillWidth: true
                    visible: page.locateMessage !== ""
                    type: page.locateMessageOk ? Kirigami.MessageType.Positive : Kirigami.MessageType.Error
                    text: page.locateMessage
                }

                Kirigami.InlineMessage {
                    Layout.fillWidth: true
                    visible: page.formError !== ""
                    type: Kirigami.MessageType.Error
                    text: page.formError
                }
            }
        }

        // ======================================================= ahora mismo
        Rectangle {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            implicitHeight: nowLayout.implicitHeight + Kirigami.Units.largeSpacing * 2
            radius: Kirigami.Units.cornerRadius
            color: page.cardColor
            border.width: 1
            border.color: page.subtleColor

            ColumnLayout {
                id: nowLayout
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Kirigami.Units.largeSpacing
                spacing: Kirigami.Units.smallSpacing

                QQC.Label {
                    Layout.fillWidth: true
                    text: i18n("Ahora mismo")
                    font.weight: Font.DemiBold
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: Kirigami.Units.smallSpacing

                    Kirigami.Icon {
                        visible: page.weatherIconName !== ""
                        source: page.weatherIconName
                        implicitWidth: Kirigami.Units.iconSizes.smallMedium
                        implicitHeight: Kirigami.Units.iconSizes.smallMedium
                    }

                    QQC.Label {
                        Layout.fillWidth: true
                        text: page.weatherPreview
                        wrapMode: Text.WordWrap
                        font.pointSize: Math.round(Kirigami.Theme.defaultFont.pointSize * 1.15)
                    }
                }

                Flow {
                    Layout.fillWidth: true
                    spacing: Kirigami.Units.smallSpacing

                    QQC.Button {
                        icon.name: "view-refresh"
                        text: page.weatherLoading ? i18n("Consultando…") : i18n("Actualizar clima")
                        enabled: !page.weatherLoading && page.loaded
                        onClicked: page.loadWeather(true)
                    }
                }

                QQC.Label {
                    Layout.fillWidth: true
                    text: i18n("El clima se actualiza cada 15 minutos y solo se pide cuando el marco lo necesita. El reloj y la fecha se configuran en la pestaña Aspecto.")
                    font: Kirigami.Theme.smallFont
                    opacity: 0.7
                    wrapMode: Text.WordWrap
                }
            }
        }
    }
}
