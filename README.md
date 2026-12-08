# Wasap Masivo

Programa para Windows que envía mensajes masivos de WhatsApp con texto, fotos, videos, audios y documentos.

## Uso rápido

1. Abre `dist\WasapMasivo.exe`. No hace falta instalar nada; solo necesitas Google Chrome o Microsoft Edge.
2. **Conectar**: pulsa «Conectar WhatsApp» y escanea el QR desde tu teléfono (WhatsApp ➜ Dispositivos vinculados).
   La sesión queda guardada y la próxima vez se conecta sola.
3. **Contactos**: importa un Excel/CSV, pega una lista o agrégalos a mano. Elige el «País por defecto» si tus números
   no tienen código de país. Puedes descargar una plantilla de Excel desde ahí mismo.
4. **Mensaje**: escribe el texto, usa variables (`{nombre}`, `{saludo}`, columnas del Excel…), variaciones
   `{Hola|Buenas}`, emojis y formato. Agrega fotos, videos o documentos y mira la vista previa.
5. **Enviar**: ajusta las esperas, haz un **envío de prueba a tu propio número** y pulsa «Iniciar envío».
   Puedes pausar, detener y retomar más tarde (se guarda el estado de cada contacto). Al final puedes exportar
   un informe en Excel.

## Embudo de ventas (CRM)

En **5 Embudo (CRM)** los clientes se ven como tarjetas en columnas por etapa (estilo Kommo):
arrástralas para moverlas, haz clic para abrir la ficha (valor, etiquetas, seguimiento, notas, historial,
abrir chat o enviar un mensaje). Las etapas se crean, renombran, colorean, ordenan y eliminan con
«➕ Nueva etapa» y el botón ••• de cada columna.

Automatizaciones: quien recibe un envío masivo aparece en «Nuevo contacto». Cuando responde (se detecta al
momento con el programa abierto y conectado), su tarjeta parpadea y tú la mueves a la etapa que corresponda.
La primera vez el embudo trae clientes de ejemplo; se quitan con «🧹 Quitar ejemplos». Desde ••• de una etapa puedes
enviar un mensaje masivo solo a esos clientes. Los datos se guardan en `%APPDATA%\WasapMasivo\crm.json`.

## Recomendaciones para no ser bloqueado

- Envía solo a personas que aceptaron recibir tus mensajes.
- Deja entre 10 y 30 segundos de espera entre mensajes y descansos largos cada 20–30 envíos.
- Usa `{nombre}` y variaciones para que cada mensaje sea distinto.
- Si el número es nuevo, empieza con pocos envíos al día.

> El programa usa WhatsApp Web (no la API oficial de WhatsApp Business). Úsalo con responsabilidad: WhatsApp puede
> suspender números que envían spam.

## Cómo funciona

- `app.py`: interfaz gráfica (CustomTkinter).
- `wa_engine.py`: controla Chrome/Edge con Selenium. Envía con la librería
  [WA-JS de WPPConnect](https://github.com/wppconnect-team/wa-js), que usa las funciones internas de WhatsApp Web
  (rápido, sin recargar la página). Si en algún mensaje WA-JS no está disponible, ese mensaje se envía
  automáticamente abriendo el chat y simulando los clics. El usuario no elige nada.
  Cada vez que te conectas se descarga la última versión de WA-JS (y si no hay internet, se usa la copia incluida).
- `contacts.py`: importa y normaliza números (Excel, CSV, TXT) y exporta informes.
- `message.py`: variables, saludo automático y variaciones.

Tus datos (sesión del navegador, contactos, último mensaje, registro) se guardan en `%APPDATA%\WasapMasivo`.

## Compilar el .exe

Necesitas Python 3.10 o superior. Ejecuta:

```
build.bat
```

El ejecutable queda en `dist\WasapMasivo.exe`.

Para ejecutarlo sin compilar: `.venv\Scripts\python app.py`
