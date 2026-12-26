from app.core.event_loop import configure_event_loop_policy


def main() -> None:
    configure_event_loop_policy()

    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
