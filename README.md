# EC Audio · Estudios Cuevas

Herramienta web privada que extrae y convierte audio de videos individuales de YouTube autorizados y de archivos multimedia propios. Interfaz en español, adaptable a celular, sin publicidad. MP3, M4A y WAV. No necesita base de datos.

**Importante:** GitHub almacena el código. GitHub Pages es alojamiento estático y no puede ejecutar el backend Python, FFmpeg ni yt-dlp. Para que los botones funcionen, usa un servicio capaz de ejecutar Docker o un servidor propio. La interfaz se sirve desde el mismo backend; no hace falta configurar CORS ni otro alojamiento.

## 1. Subir a GitHub

1. Crea un repositorio **privado** llamado `ec-audio`.
2. Descomprime el ZIP. Sube sus archivos a la raíz del repositorio, incluyendo `.github/`.
3. No publiques claves ni archivos personales. Nunca subas un archivo `.env` con secretos.

También puedes usar el cliente Git:

```bash
git init
git add .
git commit -m "EC Audio v1.0"
git branch -M main
git remote add origin https://github.com/TU-USUARIO/ec-audio.git
git push -u origin main
```

## 2. Publicar en Render

1. En [Render](https://dashboard.render.com/), conecta tu cuenta GitHub.
2. Crea un servicio **Web Service** y selecciona `ec-audio`. Elige runtime **Docker**.
3. En Environment Variables, crea `APP_PASSWORD` con una contraseña larga y aleatoria; no uses la del ejemplo. Render asigna el puerto automáticamente.
4. Health Check Path: `/health`. Elige el plan de cómputo que corresponda y despliega.
5. Abre la URL del servicio. Cada conversión requiere la contraseña configurada en el paso 3.

Alternativamente, el archivo `render.yaml` admite despliegue como Blueprint y genera la variable APP_PASSWORD. Consulta su valor en el panel para iniciar una conversión.

El alojamiento puede bloquear, limitar o interrumpir las descargas desde YouTube. No se garantiza que todos los videos sean accesibles ni que un plan gratuito soporte conversiones largas. La aplicación no utiliza cuentas de terceros, cookies, proxies o métodos de elusión de restricciones.

## 3. Ejecutar en una computadora con Docker

```bash
docker build -t ec-audio .
docker run --rm -p 127.0.0.1:8000:10000 --env-file .env ec-audio
```

Antes de ejecutar el segundo comando, copia `.env.example` como `.env`, y reemplaza APP_PASSWORD por una contraseña robusta. Abre http://127.0.0.1:8000.

Para un VPS, usa el mismo contenedor detrás de un proxy HTTPS, limita tráfico y memoria, y protege la contraseña. No expongas directamente HTTP con credenciales.

## 4. Sin Docker, para desarrollo local

Requisitos: Python 3.11 o superior, FFmpeg y FFprobe en PATH, Node.js moderno para yt-dlp.

```bash
python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
# Linux/macOS:
export APP_PASSWORD='coloca-aqui-una-clave-segura'
# Windows PowerShell: $env:APP_PASSWORD='coloca-aqui-una-clave-segura'
python app.py
```

Abre http://127.0.0.1:8000. El servidor de desarrollo escucha solo en localhost.

Para actualizar compatibilidad con YouTube, actualiza las dependencias con `python -m pip install -U 'yt-dlp[default]'` y reinicia; en Docker reconstruye la imagen. Revisa los cambios y prueba las conversiones con contenido autorizado.

## Uso y límites

- Pega el enlace de un video individual y elige formato/calidad; o selecciona un archivo propio.
- Confirma la autorización y escribe la clave del servidor.
- Máximo: video de 60 minutos, archivo local de 100 MiB, descarga de origen de YouTube de 200 MB y salida de 250 MiB. WAV suele requerir archivos más cortos.
- Una tarea a la vez; no se procesan emisiones en directo, videos privados ni listas completas.
- La calidad seleccionada es la del archivo de salida, no una mejora de la calidad original.
- El servicio guarda archivos temporales y los elimina al finalizar o cerrarse la descarga. No conserva historial.
- El frontend informa cuando el motor no está disponible. No simula una descarga.

## Seguridad y derechos

Solo para material cuya descarga y transformación estén autorizadas tanto por los titulares de derechos como por las condiciones aplicables. Consulta los [términos de YouTube](https://www.youtube.com/t/terms). No es un servicio para descargar contenido protegido o restringido sin autorización.

La clave se valida en el servidor y no se guarda en el repositorio ni en el almacenamiento web de la aplicación. Se recomienda una contraseña aleatoria de 32 caracteres o más. Para uso público o multiusuario, amplía la autenticación, los límites de abuso y el aislamiento de procesamiento antes de desplegar.

## Verificación

```bash
python -m unittest -v
```

Pruebas: validación de URLs, autenticación, solicitudes inválidas, estado del motor, conversión real local a MP3/M4A/WAV con señal de prueba, y flujo de entrega temporal de la API de YouTube con un extractor simulado. La disponibilidad de un video real de YouTube depende de la conexión y el servicio de alojamiento y no la verifica la suite.
