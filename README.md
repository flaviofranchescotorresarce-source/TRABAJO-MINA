# Radar Minero

### [Abrir la app](https://flaviofranchescotorresarce-source.github.io/TRABAJO-MINA/)

Reúne en una sola página las ofertas de trabajo vigentes de minería, contratistas,
hidrocarburos y energía en Perú, ordenadas según `perfil.json`. Incluye remotos e
híbridos, convocatorias del Estado y los portales oficiales de las empresas.

Se renueva sola cada mañana. Cada botón **Postular** abre el aviso original.

## Cambiar lo que busca

Edita [`perfil.json`](perfil.json) aquí mismo, con el lápiz, y guarda. La página se
rehace sola en unos minutos.

## El correo diario

Cada mañana, el resumen de lo que cierra pronto y lo nuevo se publica como comentario
en el issue *Ofertas del día para ti*, y GitHub lo manda por correo al dueño del
repositorio. Para apagarlo, pon `"correo_diario": false` en `perfil.json`.

## Actualizar sin esperar a mañana

En [Actions → Radar Minero](../../actions/workflows/radar.yml), pulsa **Run workflow**.

## Usarlo en tu PC

Descarga los archivos en una carpeta, ejecuta `Actualizar ofertas.bat` y abre
`radar_minero_1.html`. Necesita Python. El detalle del puntaje está en
[`LEEME_PUNTAJE.txt`](LEEME_PUNTAJE.txt).
