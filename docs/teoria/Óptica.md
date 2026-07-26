# Óptica

# Cálculo vectorial

Se le llama **campo** a una función de variable vectorial. Si la salida de la función es también vectorial, se denomina **campo vectorial**. Si además la función es invariante en el tiempo, se dice que es un campo vectorial **estacionario**.

## Campo gradiente

Sea $f\left(x,y,z\right)$ un campo escalar *diferenciable* en un conjunto $V$, esto es, tiene derivadas parciales continuas en alguna esfera que contiene a $V$. Se define el **campo gradiente** de $f$ en $V$ como un campo vectorial cuyas componentes son las derivadas parciales de $f$ respecto de cada dimensión, es decir

$$
\nabla f=\left(\frac{\partial f}{\partial x},\frac{\partial f}{\partial y},\frac{\partial f}{\partial z}\right)
$$

Si un campo vectorial $\mathbf{F}$ es el campo gradiente de algún campo escalar, es decir, si $\nabla f=\mathbf{F}$ para alguna $f$, entonces se dice que $\mathbf{F}$ es un campo vectorial **conservativo** y que $f$ es una **función potencial** de $\mathbf{F}$.

### Diferencial de un campo escalar

Así como la diferencial de una función escalar $f\left(x\right)$ se define por $df=f'\left(x\right)dx$, se define la **diferencial de un campo escalar $f\left(\mathbf{r}\right)$** mediante $df=\nabla\mathbf{r}\cdot d\mathbf{r}$. En particular, en el espacio tridimensional se tiene

$$
df=\frac{\partial f}{\partial x}dx+\frac{\partial f}{\partial y}dy+\frac{\partial f}{\partial z}dz
$$

---

---

## Plano tangente y vector normal

### Vector normal a un plano

Sea $z=f\left(x,y\right)$ la función **explícita** de un plano $\pi$. Dicha función debe ser lineal, o sea de la forma

$$
f\left(x,y\right)=ax+by+c
$$

con $a,b,c\in\mathbb{R}$. Luego, podemos escribir cualquier punto del espacio $\left(x,y,z\right)$ que pertenece al plano de la siguiente manera

$$
\pi:\left(x,y,z\right)=\left(x,y,f\left(x,y\right)\right)=\left(x,y,ax+by+c\right)
$$

Entonces podemos reescribir la expresión como una combinación lineal de vectores,

$$
\pi:\left(x,y,z\right)=x\left(1,0,a\right)+y\left(0,1,b\right)+\left(0,0,c\right)
$$

donde $x,y$ son variables y por ende, $\left(1,0,a\right),\left(0,1,b\right)$ son los vectores directores del plano $\pi$. Así, podemos obtener el **vector normal al plano** mediante el producto vectorial de dichos vectores:

$$
\mathbf{n}=\left(1,0,a\right)\times\left(0,1,b\right)=\left|\begin{matrix} \mathbf{\^i} & \mathbf{\^j} & \mathbf{\^k} \\ 1 & 0 & a \\ 0 & 1 & b \end{matrix}\right|=-a\mathbf{\^i}-b\mathbf{\^j}+\mathbf{\^k}=\left(-a,-b,1\right)
$$

o equivalentemente,

<aside>

$$
\mathbf{n}=\left(-\frac{\partial f}{\partial x},-\frac{\partial f}{\partial y},1\right)
$$

</aside>

Por otro lado, sea $G\left(x,y,z\right)=0$ la ecuación que define al plano $\pi$ en forma **implícita**. La función $G\left(x,y,z\right)$ también debe ser lineal, o sea de la forma

$$
G\left(x,y,z\right)=ax+by+cz+d
$$

con $a,b,c,d\in\mathbb{R}$. Entonces cada punto $\left(x,y,z\right)$ de $\pi$ debe satisfacer

$$
\pi:ax+by+cz+d=0
$$

Si escribimos $d$ como $ax_0+by_0+cz_0$, obtenemos

$$
\pi:a\left(x-x_0\right)+b\left(y-y_0\right)+c\left(z-z_0\right)=0
$$

Esta vez podemos reescribir la expresión utilizando el producto escalar de vectores,

$$
\pi:\left(a,b,c\right)\cdot\left(x-x_0,y-y_0,z-z_0\right)=0
$$

Vemos que el vector $\left(a,b,c\right)$ es perpendicular a todo vector $\left(x-x_0,y-y_0,z-z_0\right)$ que pertenece al plano, luego debe ser el **vector normal al plano** $\pi$. Es decir,

<aside>

$$
\mathbf{n}=\left(\frac{\partial G}{\partial x},\frac{\partial G}{\partial y},\frac{\partial G}{\partial z}\right)=\nabla G
$$

</aside>

---

### Vector normal a una superficie

Sea $f\left(x,y\right)$ un campo escalar *diferenciable* en un conjunto $V$, esto es, tiene derivadas parciales continuas en algún círculo que contiene a $V$. Entonces existe en cada punto $\left(x_0,y_0\right)$ de $V$ un **plano** **tangente a $f$**, definido en forma **explícita** mediante

<aside>

$$
g\left(x,y\right)=\nabla f\left(x_0,y_0\right)\cdot \left(x-x_0,y-y_0\right)+f\left(x_0,y_0\right)
$$

</aside>

Este mismo **plano tangente** puede ser escrito en forma **implícita**. Al reemplazar $g\left(x,y\right)$ por $z$ y $f\left(x_0,y_0\right)$ por $z_0$, resulta

<aside>

$$
G\left(x,y,z\right)= \mathbf{n} \cdot \left(x-x_0,y-y_0,z-z_0\right)=0
$$

</aside>

Donde $\mathbf{n}$ es el **vector normal a la superficie** dada por $z=f\left(x,y\right)$ en $\left(x_0,y_0\right)$, que no es otro que el vector normal al plano tangente a la superficie en el punto dado. Es decir,

<aside>

$$
\mathbf{n}=\left(-\frac{\partial f}{\partial x}\left(x_0,y_0\right),-\frac{\partial f}{\partial y}\left(x_0,y_0\right),1\right)=\nabla G\left(x_0,y_0,z_0\right)
$$

</aside>

---

---

## Operador nabla

El **operador nabla $\nabla$** es un campo vectorial cuyas componentes son las derivadas parciales respecto de cada dimensión. En el espacio tridimensional, se define

$$
\nabla=\left(\frac{\partial}{\partial x},\frac{\partial}{\partial y},\frac{\partial}{\partial z}\right)
$$

Se puede pensar como una generalización de la derivada, y se utilizan diferentes denominaciones para las distintas operaciones con campos vectoriales:

| $\nabla f$ | El **gradiente** de un campo escalar $f$ es el resultado de operar $\nabla$ con $f$ mediante el producto usual. |
| --- | --- |
| $\nabla\cdot\mathbf{F}$ | La **divergencia** de un campo vectorial $\mathbf{F}$ es el resultado de operar $\nabla$ con $\mathbf{F}$ mediante el producto escalar. |
| $\nabla\times\mathbf{F}$ | El **rotor** de un campo vectorial $\mathbf{F}$ es el resultado de operar $\nabla$ con $\mathbf{F}$ mediante el producto vectorial. |
| $\nabla^2f$ | El **Laplaciano** de un campo escalar $f$ es el resultado de operar $\nabla$ con el gradiente de $f$ mediante el producto escalar. |

### Teorema

<aside>

Sea $\mathbf{F}$ un campo vectorial con derivadas parciales de primer orden continuas en un conjunto abierto y simplemente conexo $D$, entonces $\mathbf{F}$ **es conservativo**, es decir $\mathbf{F}=\nabla f$ para algún campo escalar $f$, si y sólo si $\nabla\times\mathbf{F}=0$.

</aside>

- ***Demostración***
    
    Si partimos de que $\mathbf{F}$ es un campo conservativo y que $f$ es una función potencial de $\mathbf{F}$, entonces tenemos que $\nabla\times\mathbf{F}=\nabla\times\nabla f$. Como $f$ es una función escalar, el vector $\nabla$ es paralelo al vector $\nabla f$ en cualquier punto de $D$. Luego $\nabla\times\nabla f=0$.
    
    Si partimos de que $\nabla\times\mathbf{F}=0$ para todo punto de $D$, entonces debemos asumir que el vector $\nabla$ es paralelo al vector $\mathbf{F}$ en cualquier punto de $D$. Entonces debe existir algún campo escalar $f$ tal que $\mathbf{F}=\nabla f$ en cualquier punto de $D$.
    
    ---
    

---

---

## Circulación de un campo vectorial

Sea $\mathbf{F}\left(x,y,z\right)$ un campo vectorial continuo en alguna curva *suave* y cerrada $C$. Se define la **integral de línea** de $\mathbf{F}$ sobre una sección de $C$ que comienza en un punto $A$ y acaba en un punto $B$ mediante

$$
\int_A^B\mathbf{F}\left(x,y,z\right)\cdot\left(dx,dy,dz\right)
$$

Sea $\mathbf{r}\left(t\right)=\left(x\left(t\right),y\left(t\right),z\left(t\right)\right)$ la función que define en forma **paramétrica** a la curva $C$. Sean $A=\mathbf{r}\left(a\right)$ y $B=\mathbf{r}\left(b\right)$. Entonces podemos reescribir la integral de línea en función de $t$,

$$
\int_a^b\mathbf{F}\left(\mathbf{r}\left(t\right)\right)\cdot d\mathbf{r}(t)
$$

En particular, si $A=B$, es decir, si la sección de curva sobre la que se integra es **cerrada**, entonces se dice que estamos hallando la **circulación** de $\mathbf{F}$ sobre $C$ y se denota

$$
\Gamma=\oint_C\mathbf{F}\cdot d\mathbf{r}
$$

### Teorema fundamental para integrales de línea

<aside>

Sea $C$ una curva suave que comienza en $A$ y acaba en $B$. Si $\mathbf{F}$ es un campo vectorial conservativo y $f$ es una función potencial de $\mathbf{F}$, es decir $\mathbf{F}=\nabla f$, y además $f$ es *continuamente diferenciable* en un conjunto abierto que contiene a $C$, entonces la integral de línea de $\mathbf{F}$ sobre $C$ es **independiente de la trayectoria** y se calcula

$$
\int_A^B\mathbf{F}\left(x,y,z\right)\cdot\left(dx,dy,dz\right)=f(B)-f(A)
$$

</aside>

- ***Demostración***
    
    Al sustituir $\mathbf{F}\left(x,y,z\right)$ por $\nabla f\left(x,y,z\right)$, tenemos
    
    $$
    \int_A^B\mathbf{F}\left(x,y,z\right)\cdot\left(dx,dy,dz\right)=\int_A^B\nabla f\left(x,y,z\right)\cdot\left(dx,dy,dz\right)
    $$
    
    Al aplicar la definición de campo gradiente, se sigue
    
    $$
    =\int_A^B\left(\frac{\partial f}{\partial x},\frac{\partial f}{\partial y},\frac{\partial f}{\partial z}\right)\cdot\left(dx,dy,dz\right)=\int_A^B\left(\frac{\partial f}{\partial x}dx+\frac{\partial f}{\partial y}dy+\frac{\partial f}{\partial z}dz\right)
    $$
    
    El término entre paréntesis es justamente la definición del diferencial total de $f$, por lo tanto
    
    $$
    =\int_A^Bdf=f(B)-f(A)
    $$
    
    ---
    

---

---

## Flujo de un campo vectorial

Sea $\mathbf{F}\left(x,y,z\right)$ un campo vectorial continuo en alguna superficie $S$ definida por $z=f\left(x,y\right)$ y $R$ es el recinto que contiene a los valores $x$ e $y$. Se define la **integral de superficie** o **flujo** de $\mathbf{F}$ a través de $S$ mediante

$$
\Phi=\iint_R\mathbf{F}\left(x,y,z\right)\cdot\mathbf{n}\;dx\;dy
$$

donde $\mathbf{n}$ es el vector normal a la superficie $S$ en cada punto. Al escribir a $S$ en forma paramétrica mediante una función $\mathbf{r}\left(s,t\right)=\left(x\left(s,t\right),y\left(s,t\right),z\left(s,t\right)\right)$, se puede entonces escribir al vector normal a $S$ en un punto cualquiera $\mathbf{p}$ como

$$
\mathbf{n}=\left(\frac{\partial\mathbf{r}}{\partial s}\left(\mathbf{p}\right)\times \frac{\partial\mathbf{r}}{\partial t}\left(\mathbf{p}\right)\right)
$$

Y si $T$ es el recinto que contiene a los valores de $s$ y $t$, la integral se puede calcular como

$$
\Phi=\iint_T\mathbf{F}\left(\mathbf{r}\left(s,t\right)\right)\cdot\mathbf{n}\;ds\;dt
$$

### Teorema de Gauss

<aside>

Sea $\mathbf{F}\left(x,y,z\right)$ un campo vectorial con derivadas parciales de primer orden continuas en un sólido *cerrado* y *acotado* $V$ con frontera $S$. Entonces el flujo de $\mathbf{F}$ a través de $S$ se puede calcular como

$$
\Phi=\oiiint_V\nabla\cdot\mathbf{F}\;dV
$$

</aside>

---

### Teorema de Stokes

<aside>

Sea $\mathbf{F}\left(x,y,z\right)$ un campo vectorial con derivadas parciales de primer orden continuas en una superficie con *dos lados* $S$ *acotada* por una curva *simple*, *cerrada* y *suave por partes* $C$. Entonces la circulación de $\mathbf{F}$ sobre $C$ es equivalente al flujo del rotor de $\mathbf{F}$ a través de $S$. Es decir,

$$
\oint_C\mathbf{F}\cdot d\mathbf{r}=\oiint_S\left(\nabla\times\mathbf{F}\right)\cdot\mathbf{n}\;dA
$$

</aside>

---

---

---

# Ondas electromagnéticas

## Electrostática

### Ley de Coulomb

Sean dos cargas puntuales $q_1$ y $q_2$. Sea $r$ la distancia entre estas.

<aside>

La **ley de Coulomb** dice que existe una **fuerza eléctrica** de magnitud

$$
F=k\frac{q_1q_2}{r^2}
$$

</aside>

Donde $k\approx8.9876\times10^9\mathrm{Nm^2C^{-2}}$ es la **constante de Coulomb**. En forma vectorial, se escribe

$$
\mathbf{F}_{12}=k\frac{q_1q_2}{r^2}\mathbf{\^{r}}_{12}
$$

Esta ecuación indica la fuerza causada por la carga $q_1$ que se ejerce sobre la carga $q_2$. $\mathbf{\^{r}}_{12}$ es el vector unitario con la dirección de la recta que contiene a ambas cargas y con sentido de $q_1$ a $q_2$.

Si consideramos que las cargas pueden ser positivas o negativas, se deduce a partir de la ecuación anterior que las cargas de mismo signo se **repelen**, mientras que las cargas de signo opuesto se **atraen**.

---

### Campo eléctrico

<aside>

El **campo eléctrico $\mathbf{E}$** es la fuerza eléctrica que una carga o conjunto de cargas ejercen en cualquier punto del espacio donde hubiese ubicada una carga puntal imaginaria de $1\mathrm{C}$. Equivalentemente, la fuerza eléctrica ejercida por campo eléctrico $\mathbf{E}$ sobre una carga $q$ es

$$
\mathbf{F}=q\mathbf{E}
$$

</aside>

---

### Ley de Gauss

<aside>

Maxwell expresa la **ley de Gauss** para el flujo de un campo eléctrico como

$$
\nabla\cdot E=\frac{\rho}{\epsilon_0}
$$

Donde $\rho$ es la **densidad de carga**. De forma equivalente, al aplicar el teorema de Gauss, se obtiene

$$
\Phi_E=\oiint_S\mathrm{E}\cdot d\mathrm{A}=\oiiint_V\mathrm{\nabla\cdot E}\;dV=\frac{Q}{\epsilon_0}
$$

</aside>

En palabras, *el flujo eléctrico sobre cualquier superficie cerrada $S$ es directamente proporcional a la carga total $Q$ contenida en ella, e inversamente proporcional a una constante $\epsilon_0=\left(4\pi k\right)^{-1}\approx8.854\times10^{-12}\mathrm{C^2\left(Nm^2\right)^{-1}}$* conocida como **permitividad eléctrica en el vacío**.

---

---

## Magnetismo

### Ley de Ampère

El movimiento de partículas con carga eléctrico genera un **campo magnético $\mathbf{B}$** en el plano perpendicular a la dirección del movimiento.

<aside>

Maxwell escribe la **ley de Ampère** de la siguiente manera

$$
\nabla\times\mathbf{B}=\mu_0 \mathbf{J}
$$

Donde $\mathbf{J}$ es la **densidad de corriente** y $\mu_0=4\pi\times10^{-7}\mathrm{T(mA)^{-1}}$ es una constante llamada **permeabilidad del vacío**. Por el teorema de Stokes, se puede reescribir como

$$
\oint_C\mathbf{B}\cdot d\mathbf{r}=\oiint_S\left(\nabla\times \mathbf{B}\right)\cdot d\mathbf{A}=\mu_0\oiint_S\mathbf{J}\cdot d\mathbf{A}=\mu_0I
$$

</aside>

En palabras, *la circulación de $\mathbf{B}$ alrededor de cualquier trayectoria cerrada $C$ es igual a $\mu_0I$, donde $I$ es la corriente total estable que pasa a través de cualquier superficie limitada por la trayectoria.*

---

### Ley de Gauss

<aside>

Maxwell escribe la **ley de Gauss** para el flujo de un campo magnético como sigue

$$
\nabla\cdot\mathbf{B}=0
$$

Al aplicar el teorema de Gauss resulta

$$
\Phi_B=\oiint_S\mathbf{B}\cdot d\mathbf{A}=\oiiint_V\nabla\cdot\mathbf{B}\;dV=0
$$

</aside>

Es decir, *el flujo de un campo magnético a través de cualquier superficie cerrada siempre es cero*.

---

### Ley de Faraday

<aside>

Maxwell escribe la **ley de Faraday** de la siguiente manera

$$
\nabla\times\mathbf{E}=-\frac{\partial \mathbf{B}}{\partial t}
$$

</aside>

Esto se traduce en que *la variación del flujo de un campo magnético a través de un circuito cerrado induce una fuerza electromotriz $\varepsilon$ en el conductor*.

En términos matemáticos,

<aside>

$$
\varepsilon=-\frac{d\Phi_B}{dt}
$$

</aside>

- ***Demostración***
    
    La diferencia de potencial, o voltaje, entre dos puntos $A$ y $B$ se define como la circulación de un campo eléctrico entre dichos puntos. Es decir,
    
    $$
    \Delta V=\int_A^B\mathbf{E}\cdot d\mathbf{r}
    $$
    
    Esto tiene sentido si consideramos que un campo eléctrico $\mathrm{E}$ es conservativo y, por ende, la circulación de dicho campo entre dos puntos es independiente de la trayectoria.
    
    Entonces, si una fuente de *fem $\varepsilon$* alimenta un circuito cerrado $C$, podemos escribir
    
    $$
    \varepsilon=\oint_C\mathbf{E}\cdot d\mathbf{r}
    $$
    
    Sea $S$ la superficie cerrada que tiene por frontera a $C$. Por la ley de Stokes, se sigue
    
    $$
    \varepsilon=\oiint_S\left(\nabla\times\mathbf{E}\right)\cdot d\mathbf{A}
    $$
    
    Este campo eléctrico no se debe a la presencia de cargas estáticas, sino que es consecuencia de la variación en el tiempo de un cambio magnético $\mathbf{B}$. Al reemplazar con la ecuación propuesta por Maxwell, se tiene
    
    $$
    \varepsilon=-\oiint_S\frac{\partial \mathbf{B}}{\partial t}\cdot d\mathbf{A}
    $$
    
    Finalmente, si suponemos que la superficie $S$, o la posición y dimensiones del circuito, no varían con el tiempo (esto se puede considerar un caso particular de la ecuación de Maxwell), podemos escribir
    
    $$
    \varepsilon=-\frac{d}{dt}\oiint_S\mathbf{B}\cdot d\mathbf{A}=-\frac{d\Phi_B}{dt}
    $$
    
    ---
    

Aquí el signo negativo indica que la *corriente inducida* en el circuito, ocasionada por la *fem inducida*, tiene una dirección tal que el campo magnético que genera es opuesto al campo eléctrico que provocó la variación en el flujo. Este enunciado se conoce como la **ley de Lenz**.

---

---

## Ecuaciones de Maxwell

Las **ecuaciones de Maxwell** son un conjunto de ecuaciones diferenciales que describen el comportamientos de los campos eléctrico $\mathbf{E}$ y magnético $\mathbf{B}$.

Las primeras dos ecuaciones, que utilizan el operador divergencia, se corresponden a la ley de Gauss aplicada a los campos eléctrico y magnético:

<aside>

$$
\nabla\cdot\mathbf{E}=\frac{\rho}{\epsilon}
$$

$$
\nabla\cdot\mathbf{B}=0
$$

</aside>

Donde $\rho$ es la densidad de carga y $\epsilon$ es la permitividad eléctrico. Las siguientes dos ecuaciones, que utilizan el operador rotor, se corresponden a las leyes de Ampère y de Faraday:

<aside>

$$
\nabla\times\mathbf{E}=-\frac{\partial\mathbf{B}}{\partial t}
$$

$$
\nabla\times\mathbf{B}=\mu\left(\mathbf{J}+\epsilon\frac{\partial\mathbf{E}}{\partial t}\right)
$$

</aside>

Donde $\mathbf{J}$ es la densidad de corriente y $\mu$ es la permeabilidad magnética.

### Ecuaciones de Maxwell en el vacío

Podemos ser aún más específicos y escribir las cuatro ecuaciones aplicadas a campos eléctricos y magnéticos en el vacío. En este caso, utilizaríamos la permitividad $\epsilon_0$ y la permeabilidad $\mu_0$ del vacío. Además, como el vacío es medio no cargado y no conductor, $\rho=0$ y $\mathbf{J}=0$. Por lo tanto,

<aside>

1. $\nabla\cdot\mathbf{E}=0$
2. $\nabla\cdot\mathbf{B}=0$
3. $\nabla\times\mathbf{E}=-\frac{\partial\mathbf{B}}{\partial t}$
4. $\nabla\times\mathbf{B}=\mu_0\epsilon_0\frac{\partial\mathbf{E}}{\partial t}$
</aside>

---

---

## Onda electromagnética

Podemos modelar el concepto de una **onda electromagnética** suponiendo una onda plana de campo eléctrico que se propaga en el vacío por el eje $x$, y que es paralela al eje $y$. Por la ley de Faraday, este campo eléctrico induce un campo magnético variante en el tiempo sobre el eje $z$ y verifican

$$
\frac{\partial E}{\partial x}=-\frac{\partial B}{\partial t}
$$

- ***Demostración***
    
    Partimos de la ecuación iii. de Maxwell:
    
    $$
    \nabla\times\mathbf{E}=-\frac{\partial \mathbf{B}}{\partial t}
    $$
    
    Podemos reescribir la ecuación como
    
    $$
    \^\mathbf{i}\left(\frac{\partial E_z}{\partial y}-\frac{\partial E_y}{\partial z}\right) -\^\mathbf{j}\left(\frac{\partial E_z}{\partial x}-\frac{\partial E_x}{\partial z}\right) + \^\mathbf{k}\left(\frac{\partial E_y}{\partial x}-\frac{\partial E_x}{\partial y}\right) = -\frac{\partial \mathbf{B}}{\partial t}
    $$
    
    Como la onda del campo eléctrico es plana y se propaga por el eje $x$, es decir $\mathbf{E}=\mathbf{E}\left(x,t\right)$, entonces el campo eléctrico no es función de $y$ ni de $z$. Por ende, se anulan las derivadas parciales respecto de dichos ejes. Entonces queda
    
    $$
    -\^\mathbf{j}\frac{\partial E_z}{\partial x} + \^\mathbf{k}\frac{\partial E_y}{\partial x}= -\frac{\partial \mathbf{B}}{\partial t}
    $$
    
    Pero también suponemos que el campo eléctrico es paralelo al eje $y$, es decir $\mathbf{E}=\^\mathbf{j}E\left(x,y\right)$, por lo que las componentes $E_x$ y $E_z$ deben ser cero. Luego se tiene
    
    $$
    \^\mathbf{k}\frac{\partial E_y}{\partial x}= -\frac{\partial \mathbf{B}}{\partial t}
    $$
    
    Vemos que el campo magnético inducido es una onda que varía temporalmente respecto del eje $z$ que se corresponde al vector unitario $\^\mathbf{k}$. Finalmente podemos escribir la ecuación como
    
    $$
    \frac{\partial E}{\partial x}= -\frac{\partial B}{\partial t}
    $$
    
    ---
    

Podemos proponer una onda armónica para el campo eléctrico propuesto, es decir

$$
E\left(x,t\right)=E_0\cos{\left[\omega\left(\frac{1}{c}x-t\right)+\varepsilon\right]}
$$

siendo $c$ la rapidez de propagación. Bajo esta suposición deduciremos que dicha constante establece una relación de proporcionalidad de los campos eléctrico y magnético mediante

$$
E=cB
$$

- ***Demostración***
    
    Partiendo de la ecuación diferencial que relaciona a los campos eléctrico y magnético, podemos integrar respecto del tiempo para encontrar la densidad de flujo magnético:
    
    $$
    B=-\int\frac{\partial E}{\partial x}\;dt
    $$
    
    Ahora podemos utilizar la ecuación sinusoidal del campo eléctrico propuesta y derivarla respecto de $x$. Se sigue
    
    $$
    B=\int \frac{E_0\omega}{c} \sin{\left[\omega\left(\frac{1}{c}x-t\right)+\varepsilon\right] }dt
    $$
    
    Al resolver la integral se obtiene
    
    $$
    B=\frac{1}{c}\,E_0 \cos{\left[\omega\left(\frac{1}{c}x-t\right)+\varepsilon\right]}
    $$
    
    Finalmente, al reutilizar la ecuación sinusoidal del campo eléctrico, resulta
    
    $$
    E=cB
    $$
    
    ---
    

De esta forma podemos concluir:

1. $E$ y $B$ tienen la misma dependencia del tiempo;
2. $\mathbf{E}$ y $\mathbf{B}$ están *en fase* en todos los puntos en el espacio;
3. $\mathbf{E}$ y $\mathbf{B}$ son *mutuamente perpendiculares* y su producto vectorial es $\mathbf{E\times B}=EB\,\^\mathbf{i}$.

---

## Rapidez de propagación

Mediante las ecuaciones de Maxwell en el vacío, podemos llegar a dos ecuaciones diferenciales de onda, para el campo eléctrico $\mathbf{E}$ y para el campo magnético $\mathbf{B}$:

$$
\nabla^2\mathbf{E}=\mu_0\epsilon_0\frac{\partial^2\mathbf{E}}{\partial t^2}
$$

$$
\nabla^2\mathbf{B}=\mu_0\epsilon_0\frac{\partial^2\mathbf{B}}{\partial t^2}
$$

- ***Demostración***
    
    Comenzamos escribiendo el triple producto vectorial como la diferencia entre el campo gradiente de la divergencia y el Laplaciano, aplicado al campo magnético. Es decir,
    
    $$
    \nabla\times\left(\nabla\times\mathbf{B}\right)=\nabla\left(\nabla\cdot\mathbf{B}\right)-\nabla^2\mathbf{B}
    $$
    
    Pero por la ecuación ii. de Maxwell, la divergencia del campo magnético es cero. Luego se tiene
    
    $$
    \nabla\times\left(\nabla\times\mathbf{B}\right)=-\nabla^2\mathbf{B}
    $$
    
    Por la ecuación iv. de Maxwell, se sigue
    
    $$
    \nabla\times\mu_0\epsilon_0\frac{\partial\mathbf{E}}{\partial t}=-\nabla^2\mathbf{B}
    $$
    
    Como $\mathbf{E}$ es una función que se comporta *bien*, las derivadas respecto del espacio y del tiempo se pueden intercambiar. Entonces podemos reescribir la ecuación como
    
    $$
    \mu_0\epsilon_0\frac{\partial}{\partial t}\left(\nabla\times\mathbf{E}\right)=-\nabla^2\mathbf{B}
    $$
    
    Ahora podemos utilizar la ecuación iii. de Maxwell. Entonces obtenemos
    
    $$
    -\mu_0\epsilon_0\frac{\partial^2\mathbf{B}}{\partial t^2}=-\nabla^2\mathbf{B}
    $$
    
    Equivalentemente,
    
    $$
    \nabla^2\mathbf{B}=\mu_0\epsilon_0\frac{\partial^2\mathbf{B}}{\partial t^2}
    $$
    
    Por otro lado, si aplicamos la propiedad inicial al campo eléctrico, tenemos
    
    $$
    \nabla\times\left(\nabla\times\mathbf{E}\right)=\nabla\left(\nabla\cdot\mathbf{E}\right)-\nabla^2\mathbf{E}
    $$
    
    Por la ecuación i. de Maxwell, se sigue
    
    $$
    \nabla\times\left(\nabla\times\mathbf{E}\right)=-\nabla^2\mathbf{E}
    $$
    
    Por la ecuación iii. de Maxwell, se sigue
    
    $$
    \nabla\times\mu_0\epsilon_0\frac{\partial\mathbf{B}}{\partial t}=-\nabla^2\mathbf{E}
    $$
    
    Como $\mathbf{B}$ es una función que se comporta *bien*, las derivadas respecto del espacio y del tiempo se pueden intercambiar. Entonces podemos reescribir la ecuación como
    
    $$
    \mu_0\epsilon_0\frac{\partial}{\partial t}\left(\nabla\times\mathbf{B}\right)=-\nabla^2\mathbf{E}
    $$
    
    Ahora podemos utilizar la ecuación iv. de Maxwell. Entonces obtenemos
    
    $$
    -\mu_0\epsilon_0\frac{\partial^2\mathbf{E}}{\partial t^2}=-\nabla^2\mathbf{E}
    $$
    
    Equivalentemente,
    
    $$
    \nabla^2\mathbf{E}=\mu_0\epsilon_0\frac{\partial^2\mathbf{E}}{\partial t^2}
    $$
    
    ---
    

Al comparar estas ecuaciones con la ecuación diferencial de onda, se halla que la rapidez de propagación de las ondas electromagnéticas en el vacío es

$$
c=\frac{1}{\sqrt{\mu_0\epsilon_0}}
$$

Lo cual da un resultado aproximado de $c\approx3\times10^8\mathrm{ms^{-1}}$, que coincide con la *velocidad de la luz* en el vacío. Esta observación da pie a pensar la naturaleza de la luz como ondas electromagnéticas.

---

# Interferencia

## **Irradiancia**

<aside>

La **irradiancia** es el valor medio temporal de *la cantidad de energía de la onda electromagnética que atraviesa una sección de un metro cuadrado, transversal a la dirección de propagación, en un lapso de un segundo*.

$$
I=\frac{\epsilon_0c}{T}\int_0^T{\left|E\right|^2dt}
$$

</aside>

Para deducir dicha expresión, se parte de que la densidad de energía $u$ de la onda electromagnética es la suma de la densidad de energía del campo eléctrico y el magnético.

$$
u=u_E+u_B
$$

La densidad de energía del campo eléctrico $u_E$ se deduce del modelo de energía eléctrica entre las placas de un capacitor, mientras que la densidad de energía del campo magnético se deduce del modelo de energía magnética dentro de un toroide.

$$
u_E=\frac{\epsilon_0}{2}\left|E\right|^2
$$

$$
u_B=\frac{1}{2\mu_0}\left|B\right|^2
$$

Sustituyendo $B$ por $E/c$ podemos escribir la densidad de energía de la onda electromagnética como

$$
u=\frac{\epsilon_0}{2}\left|E\right|^2+\frac{1}{2\mu_0c^2}\left|E\right|^2
$$

Al reemplazar $1/\mu_0$ por $\epsilon_0c^2$, obtenemos

$$
u=\frac{\epsilon_0}{2}\left|E\right|^2+\frac{\epsilon_0}{2}\left|E\right|^2=\epsilon_0\left|E\right|^2
$$

La cantidad de energía de la onda electromagnética que atraviesa una sección de área $A$, transversal a la dirección de propagación, en un lapso de tiempo $\Delta t$ se puede escribir como

$$
uV=\epsilon_0\left|E\right|^2c\Delta tA
$$

donde $V=c\Delta tA$ es el volumen atravesado. Si tomamos área y tiempo unitarios para satisfacer la definición de irradiancia, el valor medio en un **tiempo de integración $T$** es

$$
I=\frac{\epsilon_0c}{T}\int_0^T{\left|E\right|^2dt}
$$

---

## Término de interferencia

### **Módulo al cuadrado de la suma de complejos**

La suma de dos complejos $z_1=x_1+jy_1$ y $z_2=x_2+jy_2$ se puede escribir como

$$
z_1+z_2=\left(x_1+x_2\right)+j\left(y_1+y_2\right)
$$

Como para cualquier complejo $z=x+jy$, $\left|z\right|^2=x^2+y^2$, se tiene que

$$
\left|z_1+z_2\right|^2=\left(x_1+x_2\right)^2+\left(y_1+y_2\right)^2
$$

Se sigue,

$$
\left|z_1+z_2\right|^2=\left(x_1^2+2x_1x_2+x_2^2\right)+\left(y_1^2+2y_1y_2+y_2^2\right)
$$

Se puede reescribir la expresión como

$$
\left|z_1+z_2\right|^2=\left(x_1^2+y_1^2\right)+\left(x_2^2+y_2^2\right)+2\left(x_1x_2+y_1y_2\right)
$$

Los primeros dos términos equivalen a $\left|z_1\right|^2$ y $\left|z_2\right|^2$, respectivamente. Se puede comprobar que el tercero es igual a la parte real del producto $z_1z_2^*$. Por tanto,

$$
\left|z_1+z_2\right|^2=\left|z_1\right|^2+\left|z_2\right|^2+2\Re\left(z_1z_2^*\right)
$$

Ahora bien, si escribimos los complejos en forma exponencial, obtenemos

<aside>

Sean $z_1=A_1e^{j\varphi_1}$ y $z_2=A_2e^{j\varphi_2}$. Entonces

$$
\left|z_1+z_2\right|^2=A_1^2+A_2^2+2A_1A_2\cos\left(\varphi_1-\varphi_2\right)
$$

</aside>

---

Cuando dos ondas electromagnéticas generadas por una misma fuente de luz coherente, definidas mediante la intensidad de su campo eléctrico tales que

$$
E_s=A_se^{j\left[k\left(x_s-ct\right)+\phi_s\right]}
$$

$$
E_r=A_re^{j\left[k\left(x_r-ct\right)+\phi_r\right]}
$$

se superponen en un punto del espacio, la irradiancia en dicho punto es

$$
I=\frac{\epsilon_0c}{T}\int_0^T{\left|E_s+E_r\right|^2dt}
$$

Aplicando la fórmula deducida para el módulo al cuadrado de la suma de complejos, se sigue

$$
I=\frac{\epsilon_0c}{T}\int_0^T{\left[A_s^2+A_r^2+2A_sA_r\cos\left(k\left(x_s-x_r\right)+\phi_s-\phi_r\right)\right]dt}
$$

Ningún término en la integral depende del tiempo, por ende se puede resolver como

$$
I=\epsilon_0c\left[A_s^2+A_r^2+2A_sA_r\cos\left(k\left(x_s-x_r\right)+\phi_s-\phi_r\right)\right]
$$

Como la fuente es de luz coherente, el término de fase $\phi_s-\phi_r=\phi$ permanecerá constante.

<aside>

Se define el **término de interferencia** **como

$$
I_{sr}=2A_sA_r\cos\left(k\left(x_s-x_r\right)+\phi\right)
$$

</aside>

Este término interesa ya que tiene frecuencia $x_s-x_r$. Esta frecuencia se conoce como **diferencia de camino óptico** (OPD, *optical path difference*), y es lo que tratamos de determinar.

---

## **Interferómetro de Michelson**

El **interferómetro de Michelson**, representado por el siguiente esquema

![Interferómetro de Michelson 1.svg](Interfermetro_de_Michelson_1.svg)

![Interferómetro de Michelson 2.svg](Interfermetro_de_Michelson_2.svg)

permite que dos ondas electromagnéticas o *haces* de luz que provienen de una misma fuente de luz coherente interfieran en el detector.

Para ello utiliza un divisor de haz *(beamsplitter)* que divide el haz de luz que proviene de la fuente en dos ramas, mediante reflexión ****y refracción.

Posteriormente, los haces se reflejan en dos espejos y vuelven a pasar por el divisor de haz en sentido contrario. La parte que inicialmente se reflejó en el divisor de haz se refractará para llegar al detector, mientras que la parte que inicialmente se refractó en el divisor de haz se reflejará para llegar al detector. Por lo tanto, ambos haces llegarán con la misma intensidad (sin depender de las propiedades del divisor de haz).

Como resultado, en un instante dado llega al detector la superposición de dos ondas electromagnéticas desfasadas espacialmente.

---

## **Dominio de Fourier**

La luz emitida por la fuente es *no monocromática*. Esto quiere decir que un campo eléctrico $E$ es función no sólo del tiempo, sino también del color (número de onda). Por lo tanto, el término de interferencia es una función de $k$ y el OPD es la frecuencia de esta función.

$$
I_{sr}(k)=2A_sA_r\cos\left(\text{OPD}k+\phi\right)
$$

Entonces si queremos hallar el OPD, tenemos que hacer la transformada de Fourier (de forma análoga a si quisiéramos hallar la frecuencia de una señal temporal).

<aside>

$$
\mathcal{F}\left[I_{sr}(k)\right]=A_sA_r\left[e^{j\phi}\delta\left(z-\mathrm{OPD}\right)+e^{j\phi}\delta\left(z+\mathrm{OPD}\right)\right]
$$

Esta nueva función está en el dominio de Fourier $z$ de diferencias de camino óptico. El OPD es la posición en el eje $z$ de los picos.

</aside>

### Analogía con las señales temporales

La duración $T$ de una muestra de una señal temporal define la frecuencia mínima que se puede extraer de la muestra,

$$
T=\frac{1}{f_{\text{min}}}=\frac{2\pi}{\omega_\text{min}}
$$

Análogamente, el rango espectral $\Delta k\Leftrightarrow T$ define la mínima diferencia de camino óptico $\text{OPD}_\text{min}\Leftrightarrow \omega_\text{min}$.

<aside>

$$
\text{OPD}_\text{min}=\frac{2\pi}{\Delta k}
$$

</aside>

Por otro lado, el tiempo de muestreo $dt$ define la frecuencia máxima que se puede extraer de la muestra. Según el teorema de Nyquist,

$$
\frac{1}{2dt}=f_\text{max}=\frac{\omega_\text{max}}{2\pi}
$$

Análogamente, la resolución espectral $dk\Leftrightarrow dt$ define la máxima diferencia de camino óptico $\text{OPD}_\text{max}\Leftrightarrow \omega_{\text{max}}$.

<aside>

$$
\text{OPD}_\text{max}=\frac{\pi}{dk}=\pi\frac{\#\text{pixels}}{\Delta k}=\frac{\#\text{pixels}}{2\left(\frac1{\lambda_\text{min}}-\frac1{\lambda_\text{max}}\right)}
$$

</aside>

---

---

## Interferencia de ondas desfasadas continuas

Supongamos que un haz de luz coherente continua llega a un fotodetector. Este haz proviene de una muestra que oscila con frecuencia angular $\Omega$ en la dirección de propagación. Si $\beta$ es la amplitud de la oscilación, la intensidad de campo eléctrico está dada por

$$
E_s\left(t\right)=A_se^{j\left\{k\left[x_s-\beta\sin\left(\Omega t\right)-c t\right]+\phi_s\right\}}
$$

Mientras que

$$
E_r\left(t\right)=A_re^{j\left[k\left(x_r-ct\right)+\phi_r\right]}
$$

es  el campo eléctrico que describe al haz que proviene de la referencia estática.

<aside>

El término de interferencia de la señal de irradiancia es

$$
I_{sr}=\frac{2\epsilon_0cA_sA_r}{T}\int_0^T{\cos\left\{k\left[x_s-x_r-\beta\sin\left(\Omega t\right)\right]+\phi\right\}dt}
$$

</aside>

### **Tiempo de integración grande**

Supongamos que el tiempo de integración es significativamente más grande que el período de la vibración,

$$
T \gg \frac{2\pi}{\Omega}
$$

Esto implica que la interferencia no ha sido constante durante

Usando la siguiente propiedad del coseno

$$
\cos\left(x-y\right)=\cos\left(x\right)\cos\left(y\right)+\sin\left(x\right)\sin\left(y\right)
$$

Y escribiendo $\alpha=k\left(x_s-x_r\right)+\phi_s-\phi_r$ para simplificar, resulta

$$
I_{sr}=\frac{2\epsilon_0cA_sA_r}{T}\left[\cos\left(\alpha\right)\int_0^T{\cos\left(\beta\sin\left(\Omega t\right)\right)dt}+\sin\left(\alpha\right)\int_0^T{\sin\left(\beta\sin\left(\Omega t\right)\right)dt}\right]
$$

Utilizando las siguientes expansiones de las funciones de Bessel

$$
\cos\left(x\sin\left(\theta\right)\right)=J_0\left(x\right)+2\sum_{n=1}^{\infty}J_{2n}\left(x\right)\cos\left(2n\theta\right)
$$

$$
\sin\left(x\sin\left(\theta\right)\right)=J_0\left(x\right)+2\sum_{n=1}^{\infty}J_{2n-1}\left(x\right)\sin\left(\left(2n-1\right)\theta\right)
$$

El término de interferencia se puede reescribir como

$$
I_{sr}=\frac{2\epsilon_0cA_sA_r}{T}\left\{\cos\left(\alpha\right)\int_0^T{\left[J_0\left(\beta\right)+2\sum_{n=1}^{\infty}J_{2n}\left(\beta\right)\cos\left(2n\Omega t\right)\right]dt}+\sin\left(\alpha\right)\int_0^T{\left[J_0\left(\beta\right)+2\sum_{n=1}^{\infty}J_{2n-1}\left(\beta\right)\sin\left(\left(2n-1\right)\Omega t\right)\right]dt}\right\}
$$

Si el tiempo de integración $T$ es un múltiplo de $2\pi/\Omega$, las integrales temporales

---

### **Tiempo de integración pequeño**

Si suponemos que el tiempo de integración es significativamente más pequeño que el período de la vibración,

$$
T \ll \frac{2\pi}{\Omega}
$$

Entonces la señal de interferencia es constante durante el tiempo de integración:

<aside>

$$
I_{sr}\left(t\right)=2\epsilon_0cA_sA_r\cos\left\{k\left[x_s-x_r-\beta\sin\left(\Omega t\right)\right]+\phi\right\}
$$

</aside>

Depende del tiempo únicamente por la posición que la muestra tenga en ese instante, debido a la vibración.

---

### **Obtener la frecuencia de la vibración**

Es posible encontrar la frecuencia de la vibración, pero sólo en el caso en que el tiempo de integración es significativamente menor que el período de la vibración.

La técnica consiste en:

1. Adquirir suficientes señales de interferencia de la muestra que vibra; 
    
    $$
    I_{sr}\left(t\right)=2\epsilon_0cA_sA_r\cos\left\{k\left[x_s-x_r-\beta\sin\left(\Omega t\right)\right]+\phi\right\}
    $$
    
2. Obtener la distancia óptica a la referencia en cada señal y crear una nueva señal de OPD (de cada señal) en función del tiempo (de cada señal);
    
    $$
    \text{OPD}\left(t\right)=x_s-x_r-\beta\sin\left(\Omega t\right)
    $$
    
3. Obtener la frecuencia de esta señal.
    
    $$
    \mathcal{F}\left[\text{OPD}\left(t\right)\right]=x_s-x_r-\frac{\beta}{2j}\left[\delta\left(\omega+\Omega\right)-\delta\left(\omega-\Omega\right)\right]
    $$
    

---

---