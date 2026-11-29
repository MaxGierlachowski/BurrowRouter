.PHONY: test test-backend test-mobile lint backend mobile gen-api

test: test-backend test-mobile

test-backend:
	cd backend && uv run pytest -q

test-mobile:
	cd mobile && npx jest

lint:
	cd backend && uv run ruff check app tests ../scripts && uv run mypy app
	cd mobile && npx tsc --noEmit && npx expo lint

backend:
	cd backend && uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

mobile:
	cd mobile && npx expo start

gen-api:
	cd mobile && npm run gen:api
