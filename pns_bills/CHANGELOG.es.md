# Registro de cambios

Qué cambia para quien usa este módulo, una sección por versión publicada, la más reciente primero. El encabezado es la etiqueta de git. Traducción de `CHANGELOG.md`; si difieren, manda el inglés.

## owl1-1.1.26_owl2-1.1.26_owl3-1.1.26 (2026-12-27)

- Quien no es de facturación ve ya sus facturables en la pestaña Facturables de Escaneos. Hasta ahora solo podía abrirla quien estaba en facturación, así que quien mandaba tickets desde el teléfono sin ese permiso no veía ninguno. Cada uno sigue viendo solo los que envió o pagó, y no puede cambiarlos.

## owl1-1.1.25_owl2-1.1.25_owl3-1.1.25 (2026-12-26)

- Todas las versiones de Odoo: el botón Herramientas de la lista de facturables lo pinta pns_base, en el mismo sitio que en los demás módulos. Abre las mismas herramientas.

## owl1-1.1.23_owl2-1.1.23_owl3-1.1.23 (2026-12-21)

- Cada persona ve solo los facturables que envió o pagó. Los asesores contables, que gestionan los facturables en Escaneos, los siguen viendo todos. Hasta ahora cualquiera de facturación veía y podía cambiar los tickets de todos.

## owl1-1.1.22_owl2-1.1.22_owl3-1.1.22 (2026-12-21)

- Escaneos tiene una pestaña Facturables junto a la lista de todos los escaneos, con las columnas propias de los facturables (tipo, subtipo, emisor, importes) para filtrar y agrupar. Solo la ve quien puede leer facturables.

## owl1-1.1.21_owl2-1.1.21_owl3-1.1.21 (2026-12-21)

- Los campos del facturable se llaman como dicen sus etiquetas: `kind` (Tipo) y `subkind` (Subtipo), así la IA que lee el modelo los encuentra por cualquiera de los dos. La actualización pasa el antiguo concepto de cada facturable a `kind`; no se pierde nada.

## owl1-1.1.20_owl2-1.1.20_owl3-1.1.20 (2026-12-20)

- En Odoo el Concepto del facturable se llama ahora Tipo, como en el teléfono, y así se lee Tipo y Subtipo en todas partes.

## owl1-1.1.19_owl2-1.1.19_owl3-1.1.19 (2026-12-20)

- Cada facturable lleva ahora un Subtipo: el lector de la foto nombra lo que se compró dentro del concepto —en un ticket de combustible, gasóleo o gasolina— cuando el papel lo deja claro, y lo deja vacío cuando no.
- El teléfono muestra el subtipo: una columna junto al tipo en la pila de tickets, y una fila con su etiqueta en el ticket abierto.

## owl1-1.1.17_owl2-1.1.17_owl3-1.1.17 (2026-12-14)

- Odoo 15 instala la versión de Odoo 14 del módulo con su propio manifiesto (los assets en el manifiesto), y así sus pantallas funcionan allí.

## owl1-1.1.16_owl2-1.1.16_owl3-1.1.16 (2026-12-11)

- Un fichero que la IA no puede leer, o una relectura que falla, queda ahora en Escaneos con el motivo en vez de perderse.

## owl1-1.1.15_owl2-1.1.15_owl3-1.1.15 (2026-12-11)

- Un contacto creado desde un ticket ya no recibe un origen puesto por este módulo: sale con el origen vacío.

## owl1-1.1.14_owl2-1.1.14_owl3-1.1.14 (2026-12-11)

- Funciona también en Odoo 20 (la pila owl3), igual que en Odoo 16 a 19.

## owl1-1.1.13_owl2-1.1.13 (2026-12-11)

- Seguridad: el asistente de ficheros solo lee y borra lo que subió quien lo usa, vincular un pago comprueba el permiso de escritura antes de actuar, y solo Contabilidad o el sistema crean un facturable.

## owl1-1.1.12_owl2-1.1.12 (2026-12-11)

- Primera versión, para Odoo 14.0 a 19.0.
- Haz la foto de un ticket con el walkie de Secretary en el teléfono; la IA lo lee y llega a Contabilidad como facturable, con sus fotos.
- La lectura usa el proveedor de IA de tu propia empresa: cada ticket cuesta los tokens de su lectura, sin cuota por documento.
- El contable hace una factura de proveedor en borrador desde cada fila: proveedor encontrado por NIF, fecha, referencia, líneas y el impuesto de compra más cercano.
- Los justificantes del datáfono van al ticket que pagaron, y un PDF o una imagen de proveedor se convierte en facturable desde el menú Herramientas.
