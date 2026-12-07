# Docker-образ для показа: готовый UI-бандл (тот же API/UX, что у Angular-приложения).
# Исходники Angular — в ../src. Полная ng-сборка: npm install && npm run build
# (в части корпоративных сетей registry.npmjs.org недоступен из Docker).

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY docker-dist/ /usr/share/nginx/html/
EXPOSE 80
