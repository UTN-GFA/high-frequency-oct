---
title: [Nombre del módulo]
status: Borrador
date: AAAA-MM-DD
author: [usuario]
version: 0.1
---

<!--
Plantilla de Especificación de Diseño de Software (SDS) para la wiki de high-frequency-oct.
Sigue la estructura y las convenciones de arquitectura.md.
Una sección que no aplica se deja con "No aplica." y una línea de motivo; no se borra.
-->

# Especificación de Diseño de Software: [Nombre del módulo]

- [Introducción](#introducción)
  - [Propósito](#propósito)
  - [Alcance](#alcance)
  - [Definiciones y Acrónimos](#definiciones-y-acrónimos)
- [Diseño Detallado](#diseño-detallado)
  - [Funciones](#funciones)
  - [Flujo normal](#flujo-normal)
  - [Estructura Interna](#estructura-interna)
    - [Estructura de archivos y carpetas](#estructura-de-archivos-y-carpetas)
    - [Pautas de implementación](#pautas-de-implementación)
  - [Estructuras de Datos](#estructuras-de-datos)
  - [Algoritmos](#algoritmos)
  - [Manejo de Errores y Tolerancia a Fallos](#manejo-de-errores-y-tolerancia-a-fallos)
  - [Gestión de Estado](#gestión-de-estado)
  - [Registro de Decisiones](#registro-de-decisiones)
  - [Temas abiertos](#temas-abiertos)
- [Diseño de Interfaces](#diseño-de-interfaces)
  - [Interfaces Internas](#interfaces-internas)
  - [Interfaces Externas](#interfaces-externas)
  - [Interfaces de Usuario](#interfaces-de-usuario): [[Pantalla]](#pantalla)

---

## Introducción

**[Nombre del módulo]** (`hfoct.[modulo]`) es un módulo que permite [qué hace, en una o dos oraciones].

[Contexto técnico necesario para entender el resto del documento: qué se mide, con qué equipo, qué limitaciones condicionan el diseño.]

### Propósito

[Qué le permite hacer al usuario, en una oración.]

### Alcance

[Dónde se inserta el módulo: de qué módulos depende, qué módulos lo usan (ver [arquitectura](arquitectura.md#módulos)), en qué modos funciona (equipo real o simulador) y qué queda fuera.]

#### Entregables

<!-- Opcional: solo si el desarrollo se divide en etapas. Referenciar los entregables en el resto del documento como "(entregable N)". El entregable 1 es lo mínimo que un compañero necesita para medir. -->

| Entregable | Alcance |
|------------|---------|
| 1 | [Funcionalidad incluida] |
| 2 | [Funcionalidad incluida] |

### Definiciones y Acrónimos

<!-- Solo los términos propios del módulo. Los comunes están en el glosario de arquitectura.md: enlazarlos, no redefinirlos. -->

| Término | Definición |
|---------|------------|
| [Término] | [Definición. Enlazar a la sección que lo desarrolla, si existe] |

## Diseño Detallado

### Funciones

| Título | Descripción | Motivación |
|--------|-------------|------------|
| [Verbo + objeto] | [Qué hace el usuario] | [Para qué] |

### Flujo normal

```mermaid
flowchart TD
    inicio([Inicio]) --> funcion_a[Función A]
    funcion_a --> condicion{¿Condición?}
    condicion -->|Sí| funcion_b[Función B]
    condicion -->|No| funcion_a
    funcion_b --> fin([Fin])
```

[Aclaraciones sobre el flujo que no se ven en el diagrama: cuándo se guardan los datos, qué pasos se agrupan y por qué, en qué hilo corre cada paso.]

### Estructura Interna

El módulo se organiza en las capas definidas en [arquitectura](arquitectura.md#capas). Cada capa tiene una responsabilidad y solo conoce a la capa inferior.

| Capa | Tecnología | Responsabilidad | Clases |
|------|------------|-----------------|--------|
| View | PySide6 `QWidget` + pyqtgraph | Pantallas, controles y gráficos. No contiene lógica de negocio | `[Modulo]View`, … |
| ViewModel | PySide6 `QObject` con `Signal` | Estado de la sesión, acciones que dispara la vista e hilos de trabajo | `[Modulo]Session`, … |
| Model | Python puro (`dataclass`, numpy), sin importar Qt | Datos, reglas de validación, cálculo y persistencia | `[Modulo]Config`, … |
| Infraestructura | [pylablib, sistema de archivos, …] | [Acceso a hardware o a disco] | `[Clase]`, … |

```mermaid
classDiagram
    direction LR

    class ModuloSession {
        <<ViewModel>>
        +state: State
        +error_message: str
        +start() None
        +cancel() None
        +stateChanged(State)
        +errorOccurred(str)
    }

    class ModuloConfig {
        <<Model>>
        +validate() None
    }

    class SpectrometerSession {
        <<otro módulo>>
    }

    ModuloSession --> ModuloConfig
    ModuloSession --> SpectrometerSession
```

[Explicar las relaciones que no son obvias en el diagrama, por ejemplo, dependencias de un entregable posterior (líneas punteadas), clases con la misma interfaz o qué objetos viven en qué hilo.]

#### Estructura de archivos y carpetas

El código del módulo se agrupa en el paquete `src/hfoct/[modulo]/`, con un archivo por capa o por clase relevante. Los nombres de archivo siguen la convención del proyecto (minúsculas con guion bajo). La API pública del módulo se reexporta en su `__init__.py`; los demás módulos importan solo desde ahí.

```text
src/hfoct/
└── [modulo]/
    ├── __init__.py                     API pública del módulo
    ├── types.py                        Estructuras de datos simples   (Model)
    ├── config.py                       [Modulo]Config                 (Model)
    ├── session.py                      [Modulo]Session                (ViewModel)
    └── view.py                         [Modulo]View                   (View)
tests/
└── [modulo]/
    └── test_[clase].py                 [Qué se testea]
```

#### Pautas de implementación

- **La lógica no vive en la vista.** Las reglas de validación, el cálculo y la persistencia están en el Model, que no importa Qt y se testea sin `QApplication`. La vista solo muestra datos, conecta señales y llama métodos de la sesión.
- **Todo cambio de estado observable emite una señal.** Cada propiedad que la vista muestra tiene su `Signal` `<propiedad>Changed`; sin ella, la vista queda desactualizada.
- **El hilo de la interfaz nunca se bloquea.** Las operaciones de hardware, disco o cálculo pesado corren en hilos de trabajo (ver [arquitectura](arquitectura.md#modelo-de-hilos)); los métodos de la sesión que llama la vista retornan enseguida.
- **Unidades en el nombre.** Las magnitudes físicas llevan su unidad como sufijo (`line_time_us`, `min_opd_nm`); la vista puede mostrar otras unidades, pero convierte en el borde.
- **Textos de la interfaz en español; código, identificadores y docstrings en inglés.**
- **[Pauta]:** [Descripción y motivo.]

### Estructuras de Datos

<!-- Una subsección por tipo de dato o almacenamiento: tipos en memoria (dataclass), archivos de datos, configuración persistida, presets. -->

#### [Tipos en memoria / Archivos / Configuración persistida]

[Dónde se guardan, con qué formato y cuándo se crean y se borran.]

```mermaid
classDiagram
    class ModuloConfig {
        <<dataclass frozen>>
        +campo_unidad: float
    }
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `[Clase].[campo_unidad]` | `[tipo]` | [Significado, unidades, rango y formato] |

### Algoritmos

[Algoritmos no triviales del módulo: qué calculan, con qué fórmula o pasos, su costo y cómo se verifican. Citar la fuente (teoría, manual, código actual).]

### Manejo de Errores y Tolerancia a Fallos

| Situación | Comportamiento |
|-----------|----------------|
| [Situación] | [Qué hace el módulo, qué excepción lanza o qué señal emite, y qué se le informa al usuario. Marcar como **Limitación conocida** si no se resuelve] |

### Gestión de Estado

`[Modulo]Session` expone su estado como propiedad (`state`, señal `stateChanged`) para que las vistas habiliten o deshabiliten acciones.

```mermaid
stateDiagram-v2
    [*] --> EstadoA
    EstadoA --> EstadoB: Acción (método)
    EstadoB --> EstadoA: Volver
    EstadoB --> [*]
```

| Estado | Descripción |
|--------|-------------|
| `EstadoA` | [Qué está haciendo el usuario o el sistema] |

Reglas de transición:

- [Qué acciones están permitidas en cada estado y qué pasa con las demás.]

### Registro de Decisiones

| Decisión | Motivación |
|----------|------------|
| [Decisión] | [Motivo y alternativas descartadas. **Pendiente** si falta, con la recomendación] |

### Temas abiertos

- [ ] **[Tema].** [Descripción, qué hay que verificar y antes de qué entregable.]

## Diseño de Interfaces

### Interfaces Internas

API pública que el módulo expone a la vista y a otros módulos (lo reexportado en `hfoct/[modulo]/__init__.py`).

#### Propiedades

| Propiedad | Tipo | Señal | Descripción |
|-----------|------|-------|-------------|
| `state` | `[Modulo]Session.State` | `stateChanged` | Estado actual (ver [Gestión de Estado](#gestión-de-estado)) |
| `error_message` | `str` | `errorOccurred` | Mensaje del último error |

#### Métodos

| Método | Hilo | Propósito | Errores |
|--------|------|-----------|---------|
| `start() -> None` | GUI, no bloquea | [Propósito] | [Condición → excepción o señal] |

#### Señales

| Señal | Argumentos | Descripción |
|-------|------------|-------------|
| `errorOccurred` | `str` | Ocurrió un error |

### Interfaces Externas

| Sistema | Relación | Implicación |
|---------|----------|-------------|
| [Sistema: hardware, biblioteca, notebooks, otro módulo] | [Cómo interactúa con este módulo] | [Qué hay que hacer o sincronizar] |

### Interfaces de Usuario

En esta sección se describen las pantallas, pestañas, paneles y diálogos del módulo, y dónde se ubican en la [ventana principal](arquitectura.md#ventana-principal).

#### [Pantalla]

[Descripción de la pantalla y de los datos que muestra. Un boceto en bloque de texto ayuda.]

| Control | Acción |
|---------|--------|
| [Control] | [Método de la sesión que llama y efecto visible] |
