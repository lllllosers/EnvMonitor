def pytest_addoption(parser):
    parser.addoption("--integration", action="store_true", help="Run PostgreSQL integration tests on envmonitor_test")
