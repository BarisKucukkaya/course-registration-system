import azure.functions as func

from functions.handlers import bp

app = func.FunctionApp()
app.register_functions(bp)
