def pytest_terminal_summary(terminalreporter) -> None:
    try:
        from check_byte_cap import measurements_json
    except ImportError:
        return

    terminalreporter.write_sep("=", "S1b4 measurements")
    terminalreporter.write_line(measurements_json())
