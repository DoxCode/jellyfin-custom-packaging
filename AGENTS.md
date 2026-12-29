# Jellyfin Custom · Packaging

Empaquetado de `DoxCode/jellyfin-custom-packaging`, basado en `jellyfin/jellyfin-packaging` (`v12.4-202610261649`). Ejecuta los comandos desde la raíz de este repositorio.

## Antes de editar

- Comprueba `git rev-parse --show-toplevel`, `git status -sb`, `git branch -vv`, `git remote -v` y `git submodule status`. Conserva los cambios existentes. `origin` es el fork y el remoto `upstream` es el oficial.
- Desarrolla en `custom` o en una rama acordada. Reserva `master` para versiones aprobadas y la rama local `upstream` para tags oficiales exactos. Requiere autorización expresa para commits, pushes, eliminación de ramas, operaciones destructivas, publicación de imágenes y despliegues.
- Si está disponible, consulta [la guía general](../AGENTS.md). Limita los cambios a empaquetado, dependencias, Docker, submódulos y CI. Desarrolla funcionalidades en los repositorios independientes `../web/` y `../server/` tras leer sus guías. Nunca edites fuentes dentro de los submódulos.

## Estado comprobado en la base 12.4

- `.gitmodules` usa URLs oficiales sin rama explícita. Los commits registrados de `jellyfin-web` (`89c5119aed`) y `jellyfin-server` (`54d48fa446`) son anteriores a 12.4. El tercer submódulo, `jellyfin-server-windows`, queda fuera del flujo Docker personalizado.
- **El argumento de versión de `build.py` no selecciona las fuentes.** Comprueba las URL y los SHA efectivos antes de compilar. Inicializar los punteros registrados por sí solo no proporciona Web y Server 12.4.
- `checkout.py` inicializa todos los submódulos y restablece sus índices y árboles de trabajo. Si falta el tag en Web o Server, avisa y recurre a `origin/master`. Para Windows usa siempre `origin/master`. Evita ejecutarlo sobre trabajo local o después de seleccionar los commits personalizados.
- En `.github/workflows/` se conservan los flujos oficiales de release, preview y unstable. `unstable-build.yaml` declara una ejecución semanal. Comprueba en GitHub cuáles están habilitados antes de operar. Falta `publish-docker.yml` y los canales personalizados `dev` y `stable` están pendientes.

## Construcción oficial de referencia

1. Reutiliza `build.py`, `build.yaml`, `docker/Dockerfile` y `requirements.txt`. Prepara Linux AMD64 con Docker, Buildx, Git y Python 3. Instala GitPython, PyYAML y packaging con `python -m pip install -r requirements.txt` en un entorno aislado.
2. Verifica los commits de Packaging, Web y Server con `git rev-parse HEAD`, `git -C jellyfin-web rev-parse HEAD` y `git -C jellyfin-server rev-parse HEAD`. Registra los SHA completos. Comprueba que correspondan a la versión que se desea construir.
3. Conserva historial suficiente en ambos submódulos. `build.py` busca commits antecesores definidos en `build.yaml` para pasar versiones al Dockerfile. Para las fuentes 12.4 comprueba Node.js 24 y .NET 10 en el registro de compilación. Los valores por defecto del Dockerfile son 20 y 8.0.
4. Con las fuentes verificadas, usa `python build.py v12.4 docker amd64 --local`. El script ejecuta un contenedor privilegiado para preparar QEMU incluso en AMD64. Usa un entorno de compilación preparado para ello. `--local` añade `--load` y evita crear manifiestos y publicar en los registros oficiales.
5. El Dockerfile compila Web con npm y Webpack, publica Server con .NET y combina ambos en Debian Trixie con `jellyfin-ffmpeg8`. Server sirve `/jellyfin/jellyfin-web` sin Node.js en ejecución. Localiza la imagen en la salida de Buildx y confirma su ID con `docker image ls`. Para esta versión el patrón es `jellyfin/jellyfin:12.4-amd64.YYYYMMDD-HHMMSS`.

## Publicación personalizada prevista

Implementar este flujo corresponde a una tarea independiente. Antes de habilitarlo, revisar y deshabilitar o sustituir los workflows de publicación heredados. Mantener el lanzamiento manual mediante `workflow_dispatch` en `.github/workflows/publish-docker.yml`.

1. Para producción, usar Packaging aprobado de `master`. Configurar en `.gitmodules` las URL `https://github.com/DoxCode/jellyfin-custom-web.git` y `https://github.com/DoxCode/jellyfin-custom-server.git`, ambas con `branch = master`. Verificar las aprobaciones de los dos proyectos.
2. En un checkout limpio de CI, actualizar exclusivamente esos módulos con `git submodule update --init --remote --checkout -- jellyfin-server jellyfin-web`. Registrar los tres SHA efectivos por ejecución sin exigir commits de punteros en cada publicación. Reservar `custom` para posibles builds de desarrollo.
3. Construir localmente como se indica arriba. Arrancar la imagen exacta con `/config` y `/cache` aislados. Verificar Linux AMD64, estado saludable, respuesta satisfactoria de `/health` y HTML de Jellyfin en `/web/` por el puerto 8096. Si falla, revisar logs y detener la publicación.
4. Etiquetar el ID validado con una versión única que distinga base y compilación, por ejemplo `ghcr.io/<propietario>/jellyfin-custom:12.4-custom.1.1`. Confirmar el destino antes de publicar. Usar `GITHUB_TOKEN` con permisos mínimos (`contents: read`, `packages: write`). Nunca guardar ni imprimir secretos. Asociar la etiqueta y el digest publicado a los tres SHA.
5. Separar publicación y despliegue. Portainer debe usar una etiqueta versionada y conservar montajes, redes, puertos y dispositivos. Respaldar `/config` antes de migraciones y mantener la versión anterior recuperable.

En cada actualización oficial, coteja tags de los tres proyectos, requisitos de Node.js y .NET, historial de submódulos, FFmpeg, imagen base, argumentos y etiquetas reales de salida. Valida en un entorno independiente e informa de las comprobaciones pendientes antes de promover la versión.
