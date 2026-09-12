def pytest_terminal_summary(terminalreporter) -> None:
    from check_runtime import measurements_json

    terminalreporter.write_sep("=", "S1b3 measurements")
    terminalreporter.write_line(measurements_json())
