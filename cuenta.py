from math import pi

d = 11.3 / 100
h = 2 / 100

r = d / 2
g = (r**2 + h**2)**(1/2)

#A = pi*r*g + pi*r**2

#print(r, g, A)

freq = [1, 10, 100, 1000, 10000]

for f in freq:
    print(f"{17.6 / f**2 *1e3}mm")
