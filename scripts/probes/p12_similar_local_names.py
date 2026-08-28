# MUST BE ACCEPTED: local names that start with the package name are not imports.
loadbearing_rate = 0.75
loadbearing = {"followed": 3, "reverted": 1}


def loadbearing_summary(data):
    return sum(data.values())


print(loadbearing_summary(loadbearing), loadbearing_rate)
