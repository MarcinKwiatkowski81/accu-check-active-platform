from desktop_i18n import translate


def test_desktop_supports_english_and_polish_ui_text():
    assert translate("overview", "en") == "Overview"
    assert translate("overview", "pl") == "Przegląd"
    assert translate("report_logbook", "pl") == "Szczegółowy dziennik"
